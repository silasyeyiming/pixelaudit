"""Recompute version-bound public examples from the supplied synthetic traces."""

import argparse
import json
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def refresh(cli, write):
    version = tomllib.loads((ROOT / "Cargo.toml").read_text())["package"]["version"]
    if subprocess.check_output([cli, "--version"], text=True).strip() != "pixelaudit " + version:
        raise ValueError("Build the matching CLI first")
    golden = ROOT / "tests/golden"

    def run(*args, code=0, cwd=ROOT):
        proc = subprocess.run([cli, *args], capture_output=True, cwd=cwd, timeout=60)
        if proc.returncode != code or proc.stderr or proc.stdout.count(b"\n") != 1:
            raise ValueError(f"Unexpected CLI output for {args[0]}")
        return proc.stdout

    def save(name, raw):
        target = ROOT / "contracts/examples" / (name + ".json")
        json.loads(raw)
        if write:
            target.write_bytes(raw)
        elif target.read_bytes() != raw:
            raise ValueError(f"Stale generated example {name}")

    with tempfile.TemporaryDirectory() as folder:
        choices = [
            ("answer-v2", "--answer=2"),
            ("answer-v3", "--answer=3"),
            ("summary", "--summary"),
        ]
        if (ROOT / "contracts/json-v2.schema.json").is_file():
            choices.append(("json-v2", "--json=2"))
        for name, option in choices:
            out = Path(folder) / name
            raw = run(
                "recheck",
                "--previous-run",
                golden / "B",
                "--suite",
                golden / "suite.json",
                "--policy",
                golden / "full.json",
                "--ref",
                golden / "A",
                "--cand",
                golden / "C",
                option,
                "-o",
                out,
            )
            d = json.loads(raw)
            if d["decision"] != "SYNTHETIC_ONLY" or d["changes"]["resolved"] != 1:
                raise ValueError("Check the original synthetic comparison")
            save(name, raw)
            if name == "answer-v2":
                save("evidence-v2", (out / "evidence.json").read_bytes())
            if name == "summary" or name == "json-v2":
                save(name + "-detail", run(*d["sample_argv"][1:], cwd=out))
            if name != "answer-v3":
                save(name + "-error", run("inspect", out, option, "--expect", "0" * 64, code=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--binary", type=Path, default=ROOT / "target/release/pixelaudit")
    args = parser.parse_args()
    refresh(args.binary.resolve(strict=True), args.write)
