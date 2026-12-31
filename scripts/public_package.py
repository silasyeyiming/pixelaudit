"""Package a trusted, locally compiled CLI with notices. No project files are discovered by glob."""

import argparse
import gzip
import hashlib
import io
import json
import re
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path

from . import public_inputs, verify_linux

NATIVE = "aarch64-apple-darwin"
EMULATED = "x86_64-unknown-linux-musl"
GNU = {"x86_64-unknown-linux-gnu": ("x86_64", 62), "aarch64-unknown-linux-gnu": ("aarch64", 183)}
TARGETS = (NATIVE, EMULATED, *GNU)
NOTICE_PREFIXES = ("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE", "CREDITS", "UNLICENSE")
# Public synthetic examples are intentionally tiny, reproducible and fixed.
PRACTICE = {
    "ref.npy": "67619b3073a1dbb373e7de87550ecb3ce164626bc67c61f225eb2ea89fc4fdd6",
    "cand.npy": "4a66aeab4083936050c4fc77ec80e5518a305ff78e4e4fd2e410f9d535d5e5d2",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def plain(path):
    check(
        path.is_file()
        and path.resolve(strict=True) == path
        and path.stat().st_size <= 32 * 1024 * 1024,
        "invalid release file",
    )
    return path.read_bytes()


def name_of(version, target):
    check(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?", version), "version")
    check(target in TARGETS, "platform")
    platform = "linux-" + GNU[target][0] + "-gnu" if target in GNU else target
    return f"pixelaudit-{version}-{platform}"


def compressed(name, files):
    """Sorted plain files, a single root, fixed timestamps and no build paths."""
    buf = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=buf, filename="", mode="wb", mtime=0) as output,
        tarfile.open(fileobj=output, mode="w|", format=tarfile.USTAR_FORMAT) as tar,
    ):
        for key, (data, mode) in sorted(files.items()):
            full = name + "/" + key
            check(
                all(
                    re.fullmatch(r"[A-Za-z0-9_.+-]+", p) and not p.endswith(".")
                    for p in full.split("/")
                ),
                "invalid member",
            )
            member = tarfile.TarInfo(full)
            member.mode = mode
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return buf.getvalue()


def notices(source: Path, target, *, offline=True):
    def run(*args):
        return subprocess.check_output(args, cwd=source, text=True).strip()

    metadata = json.loads(
        run(
            "cargo",
            "metadata",
            "--format-version",
            "1",
            "--locked",
            *(["--offline"] if offline else []),
            "--filter-platform",
            target,
        )
    )
    lock = tomllib.loads(plain(source / "Cargo.lock").decode())["package"]
    locked = {(entry["name"], entry["version"]): entry for entry in lock}
    files = {}
    libraries = []
    for dep in sorted(metadata["packages"], key=lambda p: (p["name"], p["version"])):
        name, version = dep["name"], dep["version"]
        if name == "pixelaudit":
            continue
        key = f"{name}-{version}"
        entry = locked[(name, version)]
        check(
            dep["source"] == entry["source"] and entry["source"].startswith("registry+"),
            "foreign crate",
        )
        folder = Path(dep["manifest_path"]).parent
        authorship = []
        for f in sorted(folder.iterdir()):
            if f.name.upper().startswith(NOTICE_PREFIXES) and f.is_file():
                data = plain(f)
                check(data.strip(), f"empty notice {key}/{f.name}")
                member = f"notices/{key}/{f.name}"
                files[member] = (data, 0o644)
                authorship.append(member)
        check(authorship and dep["license"], f"missing notices {key}")
        # Keep the independent text even when a crate also supplies an alternative license.
        if re.search(r"\bUnlicense\b", dep["license"], flags=re.IGNORECASE):
            check(
                any("UNLICENSE" in Path(n).name.upper() for n in authorship),
                f"missing Unlicense text {key}",
            )
        libraries.append(
            {
                "crate": name,
                "version": version,
                "license": dep["license"],
                "crate_sha256": entry["checksum"],
                "notices": authorship,
            }
        )
    docs = Path(run("rustc", "--print", "sysroot")) / "share/doc/rust"
    for f in [docs / "COPYRIGHT-library.html", *sorted((docs / "licenses").glob("*.txt"))]:
        member = "notices/rust/" + f.name
        files[member] = (plain(f), 0o644)
    check(
        "notices/rust/Apache-2.0.txt" in files and "notices/rust/MIT.txt" in files, "rust notices"
    )
    files["notices/packages.json"] = (encode(libraries), 0o644)
    return files


def check_cli(target, binary, version):
    """Reject accidental cross-version or wrong-platform builds without running them.

    This consistency check is not an authenticity decision. Release operators
    must verify the source, toolchain and independently reproduced CLI digest.
    """
    marker = f"PixelAudit CLI {version}\n".encode()
    check(
        binary.count(b"PixelAudit CLI ") == 1 and marker in binary,
        "missing candidate version marker",
    )
    if target == NATIVE:
        # Little-endian Mach-O, CPU_TYPE_ARM64, MH_EXECUTE.
        valid = binary.startswith(b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01") and (
            binary[12:16] == b"\x02\0\0\0"
        )
    else:
        # ELF64 little-endian executable or PIE, with the requested machine.
        valid = (
            target in (EMULATED, *GNU)
            and binary.startswith(b"\x7fELF\x02\x01")
            and binary[16:18] in (b"\x02\0", b"\x03\0")
            and int.from_bytes(binary[18:20], "little") == GNU.get(target, ("", 62))[1]
        )
    check(valid, "binary platform mismatch")


def minimal(source, target, binary, receipt, *, offline=True):
    version = tomllib.loads(plain(source / "Cargo.toml").decode())["package"]["version"]
    check(receipt.get("format") == "pixelaudit.local-build/1", "unexpected receipt format")
    check(receipt.get("version") == version, "source version mismatch")
    check(receipt.get("target") == target and target in TARGETS, "receipt target mismatch")
    check(receipt.get("binary_sha256") == sha(binary), "binary digest")
    check(
        receipt.get("inputs_sha256") == public_inputs.fingerprint(public_inputs.inputs(source)),
        "build fingerprint mismatch",
    )
    check_cli(target, binary, version)
    platform = (
        "macOS arm64. This local build has an ad hoc signature only. No notarization."
        if target == NATIVE
        else "Experimental Linux x86_64 musl cross-build. No native verification. Do not distribute."
    )
    if target in GNU:
        platform = f"Ubuntu 24.04 · Linux {GNU[target][0]} GNU. The highest referenced glibc symbol is {receipt['elf']['glibc_symbols_through']}. See build.json for shared library dependencies. No Rust installation required. 无需安装 Rust，架构与发行版须匹配。"
    samples = {}
    for name, pin in PRACTICE.items():
        data = plain(source / "examples/start" / name)
        check(sha(data) == pin, "practice array digest")
        samples[name] = (data, 0o644)
    guide = f"""# PixelAudit {receipt["version"]}

{platform}

## Compare two local model inputs · 本地比较两份模型输入

Verify this archive using a digest obtained independently from a trusted source.
从可信的独立渠道核验压缩包摘要。在解包目录运行，参考端在前，输出名不可占用。
Run from the extracted folder. The reference goes first. Use a new output path.

```sh
./pixelaudit diff ref.npy cand.npy --explain -o input.html
```

Open `input.html` locally. The supplied synthetic pair differs at one pixel
(three values). `DIFF / 1` is expected. For a match, compare `ref.npy` with itself
using `-o same.html`. Bare arrays cannot establish source identity or accuracy.
If the file exists, keep it and use `-o input-new.html`. For your own inputs,
replace both paths and verify their layout. Reports are private. Include full
pixel previews only with permission using `--preview local`.

用浏览器打开 `input.html`。内置合成练习有一个像素的三个值不同，预期 `DIFF / 1`。
将第二个文件也换成 `ref.npy`，输出换成 `-o same.html`，可验证一致结果。
如重名，保留旧文件并改用 `-o input-new.html`。使用自己的输入时替换两条路径并核实布局。
数组本身不能证明同源或模型精度。报告仅供本地复核，明确允许嵌入像素时才加 `--preview local`。

## More paths · 其他入口

- `./pixelaudit guide start --english` or `./pixelaudit guide start` for the Chinese guide.
- `./pixelaudit demo --preview local -o demo` creates `demo/index.html` from synthetic data.
  Exit 0 means creation succeeded. The first comparison shows a difference (1).
  命令返回 0 表示生成成功，打开网页可见首例差异（1）。请选用新目录。
- `./pixelaudit compare --batch demo/records -o audit` checks the sample batch.
  Open `audit/index.html` to find 640 pixels on y=499. Exit 1 is expected.
  生成演示后可直接核对同一批次，查看第 499 行（从 0 开始）。预期返回 1。
- `2` can mean missing evidence or an error. Check the status before acting.
  2 可能是缺证或错误，要看具体状态，不得据此放行。

The small CLI package contains the program, startup files, notices and practice
pair. For capture examples use the matching source after permission.
采集需要另行授权，示例和适配器见对应版本源码。无需上传材料。
"""
    return {
        "pixelaudit": (binary, 0o755),
        "START.md": (guide.encode(), 0o644),
        **samples,
        "LICENSE": (plain(source / "LICENSE"), 0o644),
        "THIRD_PARTY.md": (plain(source / "THIRD_PARTY.md"), 0o644),
        "build.json": (encode(receipt), 0o644),
        **notices(source, target, offline=offline),
    }


def with_checksums(files):
    check("SHA256SUMS" not in files, "unexpected existing checksums")
    text = "".join(f"{sha(data)}  {key}\n" for key, (data, _) in sorted(files.items()))
    return dict(files, SHA256SUMS=(text.encode(), 0o644))


def verify(path: Path, target: str):
    """Reconstruct every file on the independent host before any CLI execution.

    The CLI bytes are supplied by the artifact. This gate checks their platform,
    identity and packaging, without claiming to reproduce the compiler output.
    A fresh verifier may need Cargo to fetch dependencies from the locked graph.
    """
    source = Path(__file__).resolve().parents[1]
    version = tomllib.loads(plain(source / "Cargo.toml").decode())["package"]["version"]
    name = name_of(version, target)
    check(path.name == name + ".tar.gz" and not path.is_symlink(), "archive identity")
    path = path.resolve(strict=True)
    raw = plain(path)
    with tempfile.TemporaryDirectory() as tmp:
        folder = verify_linux.unpack(path, Path(tmp).resolve(), name)
        binary = plain(folder / "pixelaudit")
        check_cli(target, binary, version)
        receipt = public_inputs.receipt(source, target, folder / "pixelaudit")
        check(plain(folder / "build.json") == encode(receipt), "unexpected build record")
        files = minimal(source, target, binary, receipt, offline=False)
        expected = with_checksums(files)
        # Regenerate the complete deterministic archive, including tar metadata
        # and the end of the gzip stream. Reject extra or unaccounted bytes.
        check(compressed(name, expected) == raw, "distribution differs from the locked sources")
    return {
        "sha256": sha(raw),
        "version": version,
        "target": target,
        "source": receipt["source_commit"],
        "binary_sha256": receipt["binary_sha256"],
        "libraries": len(json.loads(files["notices/packages.json"][0])),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify",
        type=Path,
        metavar="ARCHIVE",
        help="Check the archive with the matching native toolchain before running it.",
    )
    parser.add_argument("build", type=Path, nargs="?")
    parser.add_argument("dest", type=Path, nargs="?")
    parser.add_argument("target", choices=TARGETS)
    args = parser.parse_args()
    if args.verify is not None:
        if args.build is not None or args.dest is not None:
            parser.error("expected --verify ARCHIVE TARGET")
        print("PIXELAUDIT_HOST_OK", json.dumps(verify(args.verify, args.target), sort_keys=True))
        return
    if args.build is None or args.dest is None:
        parser.error("expected BUILD_DIR NEW_DIR TARGET")
    source = Path(__file__).resolve().parents[1]
    build = args.build.resolve(strict=True)
    folder = build / args.target
    raw = plain(folder / "pixelaudit")
    receipt = json.loads(plain(folder / "build.json"))
    check(
        json.loads(plain(build / "inputs.json")) == public_inputs.inputs(source),
        "stale source tree",
    )
    check(
        receipt == public_inputs.receipt(source, args.target, folder / "pixelaudit"), "stale build"
    )
    name = name_of(receipt["version"], args.target)
    members = with_checksums(minimal(source, args.target, raw, receipt))
    binary = compressed(name, members)
    args.dest.mkdir(mode=0o700)
    with (args.dest / (name + ".tar.gz")).open("xb") as output:
        output.write(binary)
    print(sha(binary) + "  " + name + ".tar.gz")


if __name__ == "__main__":
    main()
