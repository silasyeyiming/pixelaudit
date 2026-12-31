"""Exercise one unchanged native archive in an offline Ubuntu environment without Rust."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOSTS = {
    "x86_64": (62, "Advanced Micro Devices X86-64", "/lib64/ld-linux-x86-64.so.2"),
    "aarch64": (183, "AArch64", "/lib/ld-linux-aarch64.so.1"),
}
PRACTICE = ("ref.npy", "cand.npy")


def expect(test, what):
    if not test:
        raise ValueError(what)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_pin(path, expected):
    expect(
        isinstance(expected, str)
        and re.fullmatch("[0-9a-f]{64}", expected)
        and path.is_file()
        and not path.is_symlink()
        and path.stat().st_size <= 32 * 1024 * 1024
        and sha(path) == expected,
        "archive differs from independently verified host bytes",
    )


def canonical_json(path):
    raw = path.read_bytes()
    value = json.loads(raw)
    expected = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    expect(raw == (expected + "\n").encode(), "non-canonical package JSON")
    return value


def verify_notices(pkg, files):
    # The host checks the full platform-specific graph against Cargo metadata.
    # Inside the offline container check each declaration independently against
    # Cargo.lock, including the direct dependencies required by this package.
    deps = canonical_json(pkg / "notices/packages.json")
    lock = tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
    keys = {(i["name"], i["version"]): i["checksum"] for i in lock if "checksum" in i}
    app = next(i for i in lock if i["name"] == "pixelaudit")
    required = {spec.split()[0] for spec in app["dependencies"]}
    expect(isinstance(deps, list) and deps, "dependency inventory")
    declared = set()
    manifest = {"notices/packages.json"}
    for d in deps:
        expect(
            isinstance(d, dict)
            and d.keys() == {"crate", "version", "crate_sha256", "license", "notices"},
            "dependency entry",
        )
        key = (d["crate"], d["version"])
        expect(
            key not in declared
            and key in keys
            and keys[key] == d["crate_sha256"]
            and isinstance(d["license"], str)
            and d["license"].strip()
            and isinstance(d["notices"], list)
            and d["notices"],
            "dependency identity",
        )
        declared.add(key)
        prefix = f"notices/{key[0]}-{key[1]}/"
        for notice in d["notices"]:
            expect(
                isinstance(notice, str)
                and notice in files
                and notice not in manifest
                and notice == prefix + Path(notice).name,
                "misplaced or repeated dependency notice",
            )
            manifest.add(notice)
    expect(required <= {key[0] for key in declared}, "missing direct dependency")
    rust = {
        k
        for k in files
        if re.fullmatch(r"notices/rust/(?:COPYRIGHT-library\.html|[A-Za-z0-9.+_-]+\.txt)", k)
    }
    for name in ("COPYRIGHT-library.html", "MIT.txt", "Apache-2.0.txt"):
        expect("notices/rust/" + name in rust, "missing Rust notice")
    manifest.update(rust)
    expect({k for k in files if k.startswith("notices/")} == manifest, "unlisted notice")
    expect(all((pkg / k).read_bytes().strip() for k in manifest), "empty notice")


def unpack(source, base, stem):
    with tarfile.open(source, mode="r:gz") as tar:
        entries = tar.getmembers()
        names = [i.name for i in entries]
        expect(
            names == sorted(set(names))
            and len(names) < 2048
            and sum(i.size for i in entries) < 128 * 1024 * 1024,
            "archive limits",
        )
        for i in entries:
            parts = i.name.split("/")
            expect(
                i.isfile()
                and len(parts) >= 2
                and parts[0] == stem
                and all(
                    re.fullmatch(r"[A-Za-z0-9._+-]+", p) and not p.endswith(".") for p in parts
                ),
                "unsafe file",
            )
            expect(i.mode == (0o755 if parts[1:] == ["pixelaudit"] else 0o644), "wrong mode")
        tar.extractall(base, filter="data")
    pkg = base / stem
    files = {p.relative_to(pkg).as_posix(): sha(p) for p in pkg.rglob("*") if p.is_file()}
    expect("SHA256SUMS" in files, "missing package checksums")
    del files["SHA256SUMS"]
    check = "".join(f"{files[k]}  {k}\n" for k in sorted(files))
    expect((pkg / "SHA256SUMS").read_bytes() == check.encode(), "member digest or name")
    allowed = {"pixelaudit", "build.json", "START.md", "LICENSE", "THIRD_PARTY.md", *PRACTICE}
    expect({k for k in files if not k.startswith("notices/")} == allowed, "file manifest")
    for name in ("LICENSE", "THIRD_PARTY.md", *PRACTICE):
        expect(
            sha(ROOT / ("examples/start" if name in PRACTICE else ".") / name) == files[name],
            "unexpected example or license",
        )
    proof = canonical_json(pkg / "build.json")
    version = tomllib.loads((ROOT / "Cargo.toml").read_text())["package"]["version"]
    expect(
        proof["format"] == "pixelaudit.local-build/1"
        and proof["version"] == version
        and proof["binary_sha256"] == files["pixelaudit"],
        "build identity",
    )
    guide = (pkg / "START.md").read_text()
    expect(
        guide.startswith(f"# PixelAudit {version}\n")
        and "./pixelaudit diff ref.npy cand.npy" in guide
        and "./pixelaudit demo --preview local -o demo" in guide
        and "./pixelaudit compare --batch demo/records" in guide,
        "startup instructions",
    )
    verify_notices(pkg, files)
    return pkg


def verify_elf(pkg, machine, version, sha1, inputs):
    cli = pkg / "pixelaudit"
    proof = json.loads((pkg / "build.json").read_text())
    ident = cli.read_bytes()[:20]
    arch, label, loader = HOSTS[machine]
    expect(
        ident.startswith(b"\x7fELF\x02\x01") and int.from_bytes(ident[18:20], "little") == arch,
        "ELF arch",
    )
    expect(
        proof["version"] == version
        and proof["source_commit"] == sha1
        and proof["target"] == machine + "-unknown-linux-gnu"
        and proof["binary_sha256"] == sha(cli)
        and proof["inputs_sha256"] == inputs,
        "build identity",
    )
    head = subprocess.check_output(
        ["readelf", "-W", "-h", "-l", "-d", "--version-info", cli],
        text=True,
        env=dict(os.environ, LC_ALL="C"),
    )
    libs = sorted(set(re.findall(r"Shared library: \[([^\]]+)\]", head)))
    versions = [
        tuple(int(v) for v in x.split(".")) for x in re.findall(r"GLIBC_(\d+\.\d+(?:\.\d+)?)", head)
    ]
    expect(bool(versions), "missing runtime versions")
    high = max(versions)
    expect(
        re.findall(r"^[ \t]*Machine:[ \t]*(.+?)[ \t]*$", head, re.M) == [label]
        and re.findall(r"^[ \t]*Class:[ \t]*(.+?)[ \t]*$", head, re.M) == ["ELF64"]
        and re.findall(r"\[Requesting program interpreter: ([^\]]+)\]", head) == [loader]
        and "RPATH" not in head
        and "RUNPATH" not in head
        and high <= (2, 39),
        "runtime ABI",
    )
    expect(
        "libc.so.6" in libs
        and len(libs) == head.count("(NEEDED)")
        and set(libs)
        <= {
            Path(loader).name,
            "libc.so.6",
            "libgcc_s.so.1",
            "libm.so.6",
            "libpthread.so.0",
            "libdl.so.2",
            "librt.so.1",
        },
        "unexpected dynamic dependency",
    )
    expect(
        proof["elf"]
        == dict(
            machine=label,
            interpreter=loader,
            needed=libs,
            glibc_symbols_through=".".join(map(str, high)),
        ),
        "ELF record",
    )
    loaded = subprocess.check_output(["ldd", cli], text=True)
    expect(
        "not found" not in loaded and loader in loaded.split(),
        "shared library resolution",
    )
    return proof


def exercise(pkg, folder, version):
    cli = pkg / "pixelaudit"

    def run(code, *args):
        command = [str(cli), *args]
        proc = subprocess.run(command, timeout=90, capture_output=True, cwd=folder)
        if proc.returncode != code:
            print(proc.stderr[-900:].decode(errors="replace"), file=sys.stderr)
            raise ValueError(f"{args[0]} expected {code}, got {proc.returncode}")
        return proc.stdout

    expect(run(0, "--version").decode().strip() == "pixelaudit " + version, "version")
    run(1, "diff", pkg / "ref.npy", pkg / "cand.npy", "--explain", "-o", "first.html")
    before = sha(folder / "first.html")
    run(0, "diff", pkg / "ref.npy", pkg / "ref.npy", "-o", "same.html")
    run(2, "diff", pkg / "ref.npy", pkg / "ref.npy", "-o", "first.html")
    expect(before == sha(folder / "first.html"), "overwrote first report")
    d = json.loads(run(1, "diff", pkg / "ref.npy", pkg / "cand.npy", "--json"))
    m = d["result"]["metrics"]
    expect(
        (m["different_pixels"], m["max_abs"], m["max_at_xyc"]) == (1, 0.5, [2, 1, 0]),
        "practice metrics",
    )
    run(0, "demo", "--preview", "local", "-o", "demo")
    run(1, "compare", "--batch", "demo/records", "-o", "audit")
    run(1, "inspect", "audit", "--all")
    r = json.loads((folder / "audit/report.json").read_text())
    expect(r["status"] == "DIFF" and r["engine_version"] == version, "batch")
    m = r["cases"][0]["stages"]["model_input"]["metrics"]
    expect(m["different_pixels"] == 640 and m["max_at_xyc"] == [320, 499, 0], "row and peak")
    run(
        0,
        "recheck",
        "--previous-run",
        "demo/evidence/B",
        "--suite",
        "demo/evidence/suite.json",
        "--policy",
        "demo/evidence/full.json",
        "--ref",
        "demo/evidence/A",
        "--cand",
        "demo/evidence/C",
        "-o",
        "after",
    )
    run(0, "inspect", "after", "--previous", "after/previous.json", "--all")
    expect(
        json.loads((folder / "after/changes.json").read_text())["cases"][0]["change"] == "resolved",
        "recheck",
    )
    for name in ["demo", "audit", "after"]:
        expect((folder / name / "index.html").stat().st_size > 1000, "offline HTML")
    subprocess.run(
        ["bash", ROOT / "examples/first-run.sh", "live"],
        cwd=folder,
        env=dict(os.environ, PIXELAUDIT_BIN=str(cli)),
        timeout=120,
        check=True,
    )
    run(0, "inspect", "live/audit/report", "--all")
    expect(
        json.loads((folder / "live/audit/report/report.json").read_text())["status"] == "PASS",
        "capture",
    )


if __name__ == "__main__":
    name, revision, inputs = sys.argv[1:]
    path = Path(name)
    pin = os.environ.get("PIXELAUDIT_HOST_SHA256")
    verify_pin(path, pin)
    version = tomllib.loads((ROOT / "Cargo.toml").read_text())["package"]["version"]
    machine = platform.machine()
    expect(
        platform.system() == "Linux"
        and machine in HOSTS
        and not shutil.which("rustc")
        and not shutil.which("cargo"),
        "requires a clean native Linux verifier",
    )
    stem = f"pixelaudit-{version}-linux-{machine}-gnu"
    expect(path.name == stem + ".tar.gz", "asset name")
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        pkg = unpack(path, folder, stem)
        proof = verify_elf(pkg, machine, version, revision, inputs)
        exercise(pkg, folder, version)
        verify_pin(path, pin)
        print(
            "PIXELAUDIT_NATIVE_OK",
            json.dumps(
                dict(
                    sha256=sha(path),
                    target=proof["target"],
                    version=version,
                    source=revision,
                    elf=proof["elf"],
                    checks=[
                        "demo",
                        "diff:1",
                        "same:0",
                        "overwrite:2",
                        "compare",
                        "inspect",
                        "recheck",
                        "capture",
                    ],
                ),
                sort_keys=True,
            ),
        )
