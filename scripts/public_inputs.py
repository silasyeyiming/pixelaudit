"""Fingerprint only the sources, web files and synthetic inputs compiled into the CLI."""

import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    files = [root / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    files.extend((root / "src").rglob("*.rs"))
    files.extend((root / "web").glob("report.*"))
    files.append(root / "examples/start/entries.json")
    golden = root / "tests/golden"
    data = [f for f in golden.rglob("*") if f.is_file() and f.parent != golden / "expected"]
    if len(data) != 25:
        raise ValueError("Expected exactly 25 synthetic demo inputs")
    files.extend(data)
    files.extend(root / "scripts" / name for name in ("public_build.sh", "public_inputs.py"))
    for file in files:
        if file.resolve(strict=True) != file or not file.is_file():
            raise ValueError("Invalid release source")
    return {file.relative_to(root).as_posix(): digest(file) for file in sorted(files)}


def fingerprint(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def receipt(root, target, binary):
    return {
        "format": "pixelaudit.local-build/1",
        "version": tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"],
        "target": target,
        "binary_sha256": digest(binary),
        "inputs_sha256": fingerprint(inputs(root)),
        "cargo": subprocess.check_output(["cargo", "--version"], text=True).strip(),
        "rustc": subprocess.check_output(["rustc", "-vV"], text=True).strip().splitlines(),
    }


if __name__ == "__main__":
    repo = Path(__file__).resolve().parents[1]
    if len(sys.argv) == 1:
        value = inputs(repo)
    elif len(sys.argv) == 3:
        value = receipt(repo, sys.argv[1], Path(sys.argv[2]))
    else:
        raise SystemExit("Expected zero arguments or a target and binary path.")
    print(json.dumps(value, sort_keys=True, indent=2))
