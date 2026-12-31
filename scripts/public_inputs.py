"""Fingerprint only the sources, web files and synthetic inputs compiled into the CLI."""

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    files = [root / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    for name in ("src", "web"):
        files.extend(f for f in (root / name).rglob("*") if f.is_file())
    files.append(root / "examples/start/entries.json")
    golden = root / "tests/golden"
    data = [f for f in golden.rglob("*") if f.is_file() and f.parent != golden / "expected"]
    required = {"suite.json", "full.json", "input.json", "bands-719.png"}
    required.update(f"{run}/run.json" for run in "ABCDE")
    if not required <= {str(f.relative_to(golden)) for f in data}:
        raise ValueError("Missing compiled demo input")
    files.extend(data)
    files.extend(
        root / "scripts" / name
        for name in ("public_build.sh", "public_inputs.py", "public_package.py", "verify_linux.py")
    )
    for file in files:
        if file.resolve(strict=True) != file or not file.is_file():
            raise ValueError("Invalid release source")
    # Fail closed if a new direct include is introduced outside the fingerprint.
    includes = re.compile(r'include_(?:str|bytes)!\(\s*"([^"]+)"')
    for f in [x for x in files if x.suffix == ".rs"]:
        for name in includes.findall(f.read_text()):
            if f == root / "build.rs" and name == "{n}.z":
                # A generated OUT_DIR member, whose raw source is in tests/golden.
                continue
            if (f.parent / name).resolve() not in files:
                raise ValueError("Untracked embedded input")
    return {file.relative_to(root).as_posix(): digest(file) for file in sorted(files)}


def fingerprint(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def verify_deps(root, binary):
    # Cross-check the whitelist with actual rustc dependencies, including
    # files included indirectly by macros and the embedded web application.
    inputs_set = set(inputs(root))
    target = binary.parent
    raw = binary.with_suffix(".d").read_text().splitlines()[0]
    names = shlex.split(raw.split(": ", 1)[1])
    if not names:
        raise ValueError("No compiler input list")
    for name in names:
        source = Path(name).resolve(strict=True)
        if source.is_relative_to(target) and re.fullmatch(
            r"build/pixelaudit[-/][0-9a-f]+/out/(fixtures\.rs|[0-9]+\.z)",
            source.relative_to(target).as_posix(),
        ):
            continue
        if not source.is_relative_to(root) or source.relative_to(root).as_posix() not in inputs_set:
            raise ValueError(f"Unexpected compiler input: {source.name}")


def receipt(root, target, binary):
    source = os.environ.get("GITHUB_SHA")
    if source and (
        not re.fullmatch("[0-9a-f]{40}", source)
        or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        != source
        or subprocess.check_output(["git", "status", "--porcelain"], cwd=root)
    ):
        raise ValueError("Expected the clean checked-out revision")
    record = {
        "source_commit": source,
        "format": "pixelaudit.local-build/1",
        "version": tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"],
        "target": target,
        "binary_sha256": digest(binary),
        "inputs_sha256": fingerprint(inputs(root)),
        "cargo": subprocess.check_output(["cargo", "--version"], text=True).strip(),
        "rustc": subprocess.check_output(["rustc", "-vV"], text=True).strip().splitlines(),
    }

    if target.endswith("-linux-gnu"):
        record["elf"] = elf(binary, target)
    return record


def elf(binary, target):
    def read(*args):
        return subprocess.check_output(
            ["readelf", "-W", *args, binary], text=True, env=dict(os.environ, LC_ALL="C")
        )

    header = read("-h", "-l", "-d")
    versions = read("--version-info")
    expected = {
        "x86_64-unknown-linux-gnu": (
            "Advanced Micro Devices X86-64",
            "/lib64/ld-linux-x86-64.so.2",
        ),
        "aarch64-unknown-linux-gnu": ("AArch64", "/lib/ld-linux-aarch64.so.1"),
    }[target]
    needed = sorted(set(re.findall(r"Shared library: \[([^\]]+)\]", header)))
    glibc = [
        tuple(int(x) for x in version.split("."))
        for version in re.findall(r"GLIBC_(\d+\.\d+(?:\.\d+)?)", versions)
    ]
    if not (
        re.findall(r"^[ \t]*Machine:[ \t]*(.+?)[ \t]*$", header, re.M) == [expected[0]]
        and re.findall(r"^[ \t]*Class:[ \t]*(.+?)[ \t]*$", header, re.M) == ["ELF64"]
        and re.findall(r"\[Requesting program interpreter: ([^\]]+)\]", header) == [expected[1]]
        and len(needed) == header.count("(NEEDED)")
        and "libc.so.6" in needed
        and set(needed)
        <= {
            # Some GNU linkers also name the interpreter in DT_NEEDED.
            # Bind it to the exact PT_INTERP for this architecture.
            Path(expected[1]).name,
            "libgcc_s.so.1",
            "libm.so.6",
            "libc.so.6",
            "libpthread.so.0",
            "libdl.so.2",
            "librt.so.1",
        }
        and glibc
        and max(glibc) <= (2, 39)
        and "RPATH" not in header
        and "RUNPATH" not in header
    ):
        raise ValueError("Unexpected native Linux ABI")
    return dict(
        machine=expected[0],
        interpreter=expected[1],
        needed=needed,
        glibc_symbols_through=".".join(map(str, max(glibc))),
    )


if __name__ == "__main__":
    repo = Path(__file__).resolve().parents[1]
    if len(sys.argv) == 1:
        value = inputs(repo)
    elif len(sys.argv) == 3 and sys.argv[1] == "--verify-deps":
        verify_deps(repo, Path(sys.argv[2]).resolve(strict=True))
        raise SystemExit(0)
    elif len(sys.argv) == 3:
        value = receipt(repo, sys.argv[1], Path(sys.argv[2]))
    else:
        raise SystemExit("Expected zero arguments or a target and binary path.")
    print(json.dumps(value, sort_keys=True, indent=2))
