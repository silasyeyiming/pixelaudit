"""Black-box V4 evidence checks. No product imports or JavaScript execution."""

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = Path(os.getenv("PIXELAUDIT_BIN", ROOT / "target/release/pixelaudit")).resolve()
SECRET = "PrivateLot997"
RETCODE = {"PASS": 0, "DIFF": 1, "ERROR": 2, "INCOMPLETE": 2}
# Pre-development alpha.3 SHA256SUMS, for the byte-for-byte JSON contract.
LEGACY = {
    "diff": "e3abfc3f8c2813c7fd71583a779b71ea4c7278b3cf951f3b49944ea5616624d6",
    "before": "c55887dd8fff6794183a310ff3a0361b4d68ead09a3465750bf1cae18b9d8ece",
    "after": "344257982a51659cc1918b9374c030e77dcf2cfdb1a6b3bcb706acd976fea4aa",
    "changes": "f07c47027ebb4661957bef22e3db27175ff1442284a9c348d432ed4e2a27722a",
    "before-analysis": "82306e260dddb9df8ee2049647f48a48a8f696dac0984f1e0f5d80cc4f909fea",
    "after-analysis": "a7140173ace4f0e18783c02e09e4e6e8f61588adbc7c27ed40063217966db8d2",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), "duplicate JSON key"
    return result


def invalid(value):
    raise AssertionError(f"non-finite JSON number: {value}")


def parse(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def invoke(cwd, rc, *args, stdin="", fail_write=False, env=None):
    command = [str(BIN), *map(str, args)]
    if fail_write:
        # Limit regular files, not stdout/stderr pipes. The child can create its
        # staging dir and write small JSON, but persisting the HTML must fail.
        command = [
            sys.executable,
            "-I",
            "-c",
            "import os,resource,signal,sys;"
            "resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192));"
            "signal.signal(signal.SIGXFSZ,signal.SIG_IGN);"
            "os.execv(sys.argv[1],sys.argv[1:])",
            *command,
        ]
    child_env = os.environ.copy()
    child_env.pop("PIXELAUDIT_REQUIRE_BUILD", None)
    child_env.update(env or {})
    p = subprocess.run(
        command, cwd=cwd, env=child_env, input=stdin.encode(), capture_output=True, timeout=30
    )
    assert p.returncode == rc, (args, p.returncode, p.stderr[:400], p.stdout[:400])
    return p


def clean(value):
    """Apply only to the handoff object, never to the full protocol report."""
    if isinstance(value, dict):
        assert not value.keys() & {
            "id",
            "producer",
            "ref_id",
            "cand_id",
            "source_sha256",
            "run_id",
            "suite_id",
            "policy_id",
            "file",
            "path",
            "log",
            "stderr",
            "stdout",
            "raw",
            "raw_zlib",
            "pixels",
            "points",
            "row_mae",
            "column_mae",
            "data",
            "palette",
            "environment",
        }
        for k, v in value.items():
            assert SECRET not in k
            clean(v)
    elif isinstance(value, list):
        assert len(value) <= 16
        for item in value:
            clean(item)
    elif isinstance(value, str):
        assert len(value) < 1024
        for forbidden in (
            SECRET,
            "/Users/",
            "/tmp/",
            "bands-719",
            "vector-maker",
            "fixture-no-model",
        ):
            assert forbidden not in value


def agent(cwd, command, status, *args, error=None, **opts):
    p = invoke(cwd, RETCODE[status], command, *args, "--agent", **opts)
    wire = p.stdout
    assert len(wire.splitlines()) == 1 and wire.startswith(b"{") and wire.rstrip().endswith(b"}")
    # Ignore whitespace inside string literals, including escaped quotes.
    assert not re.search(rb"\s", re.sub(rb'"(?:[^"\\]|\\.)*"', b'""', wire.rstrip(b"\r\n")))
    obj = parse(wire)
    assert obj["format"] == "pixelaudit.agent/1" and obj["command"] == command
    assert obj["status"] == status and obj["exit_code"] == p.returncode
    assert obj["scope"] in ("captured", "synthetic", "arrays", "unknown")
    assert obj["redacted"] is True and obj["next_step"].strip()
    clean(obj)
    for marker in (SECRET.encode(), str(cwd).encode()):
        assert marker not in wire and marker not in p.stderr
    if status == "ERROR":
        assert obj["error"]["code"] == error
        assert not obj.keys() & {"summary", "cases", "metrics", "report_sha256", "changes"}
    else:
        assert "error" not in obj
    return obj


def views(path, *, local=False):
    html = path.read_text(encoding="utf-8")
    payload = re.findall(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    assert len(payload) == 1 and "<" not in payload[0]
    result = parse(payload[0])
    assert result
    for v in result:
        assert ("raw" in v) != ("raw_zlib" in v)
        clean(v["agent"])
        assert v["agent"]["redacted"] is True
        assert v["preview"]["local"] is local
        if not local:
            assert v["preview"]["used"] == 0
            assert all(
                not {"pixels", "points"}.intersection(item)
                for item in v["preview"]["items"].values()
            )
    return result


def exported(view):
    if "raw" in view:
        return view["raw"].encode()
    return zlib.decompress(base64.b64decode(view["raw_zlib"], validate=True))


def batch_args(root, prev=None):
    return [
        *(("--previous", prev) if prev else ()),
        "--suite",
        root / "suite.json",
        "--policy",
        root / "policy.json",
        "--ref",
        root / "r",
        "--cand",
        root / "c",
    ]


def full_result(out, brief, expected, *, local=False, html=True):
    """Match the published report and embedded export to independently supplied counts."""
    raw = (out / "report.json").read_bytes()
    doc = parse(raw)
    idx = parse((out / "analysis.json").read_bytes())
    assert doc["schema"] == 1
    assert brief["report_sha256"] == sha(raw) == idx["report_sha256"]
    assert brief["summary"] == expected == idx["summary"]
    for k in ("scope", "status", "mode", "errors", "exit_code"):
        assert brief[k] == doc[k]
    assert brief["build_bound"] is False
    for k in ("atol", "rtol", "target_wh"):
        assert brief[k] == doc["policy"][k]
    anomaly = expected["total"] - expected["passed"]
    assert len(brief["cases"]) == min(3, anomaly)
    assert brief["omitted_cases"] == max(0, anomaly - 3)
    seen = set()
    for case in brief["cases"]:
        i = case["sample"]
        assert type(i) is int and 1 <= i <= len(doc["cases"]) and i not in seen
        seen.add(i)
        original = doc["cases"][i - 1]
        assert original["status"] != "PASS" and case["next_step"].strip()
        for key in (
            "status",
            "first_diff",
            "last_match_before",
            "final_input",
            "errors",
            "ref_geometry",
            "cand_geometry",
            "stages",
        ):
            assert case[key] == original[key], (i, key)
    if html:
        (view,) = views(out / "index.html", local=local)
        assert exported(view) == raw and view["agent"] == brief
        assert len(view["case_steps"]) == len(doc["cases"])
        assert all(s.strip() for s in view["case_steps"])
        for case in brief["cases"]:
            assert case["next_step"] == view["case_steps"][case["sample"] - 1]
        changes = out / "changes.json"
        assert view["changes"] == (parse(changes.read_bytes()) if changes.exists() else None)
    else:
        assert not (out / "index.html").exists()
    return doc


def counts(total, passed, incomplete, diff, inputs, overlap=0):
    assert total == passed + incomplete + diff - overlap
    return dict(
        total=total,
        passed=passed,
        incomplete=incomplete,
        confirmed_diff=diff,
        input_diff=inputs,
        incomplete_with_diff=overlap,
    )
