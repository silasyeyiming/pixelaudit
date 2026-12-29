"""Regression for contradictions that survive correct hashes and self-consistent status fields."""

import json
import subprocess
import sys

import numpy as np
import pytest
from test_protocol import ROOT, Pair, load, write

from examples.verify_handoff import verify
from integration.public.assertions import batch_args, invoke
from integration.public.history import splice


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


@pytest.mark.parametrize("variant", ["RANGE", "SHAPE"])
@pytest.mark.parametrize("side", ["ref", "cand"])
def test_single_side_violations_need_distinguishing_evidence(tmp_path, variant, side):
    p = Pair(tmp_path)
    p.check(0)
    old = tmp_path / "old.json"
    write(old, splice(load(p.out / "report.json"), side, variant))
    p.runs["c"]["run_id"] = "fixed"
    assert b"BASELINE_CHANGED" in p.check(2, old=old, invalid=True)


@pytest.mark.parametrize("kind", ["RANGE", "SHAPE", "SMALL", "BOTH", "ABI_SHAPE"])
def test_real_history_can_be_rechecked(pair, kind):
    p = pair
    if kind in ("RANGE", "SMALL", "BOTH"):
        ref = 1 if kind == "SMALL" else (1.25 if kind == "BOTH" else 0)
        p.put("r", "model_input", p.tensor(ref))
        p.put(
            "c",
            "model_input",
            p.tensor(np.nextafter(np.float32(1), np.float32(2)) if kind == "SMALL" else 1.25),
        )
    else:
        bad = p.image()[:-1]
        if kind == "ABI_SHAPE":
            p.put("c", "decoded", bad[None], layout="NHWC")
        else:
            p.put("c", "decoded", bad)
    case = p.check(1)[0]
    if kind == "SMALL":
        metrics = case["stages"]["model_input"]["metrics"]
        assert metrics["max_abs"] > 0 and metrics["different_elements"] == 0
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "fixed"
    p.put("c", "model_input", p.tensor(1 if kind == "SMALL" else 0))
    p.put("c", "decoded", p.image())
    p.check(int(kind == "BOTH"), old=old)
    assert p.changes["cases"][0]["change"] == ("persistent" if kind == "BOTH" else "resolved")


def test_bound_history_cannot_round_tiny_policy_to_zero(pair):
    pair.check(0)
    old = pair.root / "old.json"
    raw = (pair.out / "report.json").read_bytes()
    old.write_bytes(raw.replace(b'"rtol": 0.0', b'"rtol": 1e-400'))
    assert raw != old.read_bytes()
    pair.runs["c"]["run_id"] = "new"
    assert b"BASELINE_CHANGED" in pair.check(2, old=old, invalid=True)


def check_cli(path, directory, expected, old=None):
    args = [sys.executable, "-I", "-B", ROOT / "examples/verify_handoff.py", path, directory]
    p = subprocess.run(
        [*args, *(["--previous", old] if old else [])], capture_output=True, timeout=15
    )
    assert p.returncode == (0 if expected else 2)
    if expected:
        assert json.loads(p.stdout)["binding"] == "MATCH"
    else:
        assert not p.stdout


@pytest.mark.parametrize("kind", ["compare", "html", "array", "recheck"])
def test_handoff_tolerance_equivalence_without_binary_rounding(pair, kind):
    p = pair
    old = None
    if kind == "recheck":
        p.check(0)
        old = p.out / "report.json"
        p.runs["c"]["run_id"] = "new"
    p.prepare()
    out = p.root / ("x.html" if kind == "array" else "x")
    if kind == "array":
        args = [
            "diff",
            p.root / "r/data/model_input-None.npy",
            p.root / "c/data/model_input-None.npy",
        ]
    else:
        args = ["recheck" if old else "compare", *batch_args(p.root, old)]
        if kind != "html":
            args.append("--no-html")
    raw = invoke(p.root, 0, *args, "--agent", "--explain", "-o", out).stdout
    path = p.root / "received.json"
    assert b'"rtol":0.0' in raw
    for v in ("0", "0.0", "-0.000", "1e-400", "false", "1e9999", "1e-999999999999999999999999"):
        path.write_bytes(raw.replace(b'"rtol":0.0', b'"rtol":' + v.encode(), 1))
        check_cli(path, out, v in ("0", "0.0", "-0.000"), old)
    if kind != "array":
        path.write_bytes(raw.replace(b'"atol":1e-6', b'"atol":0.00000100000000000000000000001', 1))
        assert raw != path.read_bytes()
        check_cli(path, out, False, old)


@pytest.mark.parametrize("code", ["RANGE", "SHAPE"])
def test_even_fully_rebound_changes_cannot_bless_impossible_history(pair, code):
    p = pair
    p.check(0)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "fixed"
    p.prepare()
    out = p.root / "valid"
    raw = invoke(
        p.root, 0, "recheck", *batch_args(p.root, old), "--agent", "--no-html", "-o", out
    ).stdout
    copy = p.root / "summary"
    copy.write_bytes(raw)
    assert verify(copy, out, old)["binding"] == "MATCH"
    previous = p.root / "mixed.json"
    changed = write(previous, splice(load(old), "cand", code))
    delta = load(out / "changes.json")
    delta["previous_sha256"] = changed
    delta["cases"][0]["change"] = "resolved"
    brief = json.loads(raw)
    brief["previous_sha256"] = changed
    brief["changes_sha256"] = write(out / "changes.json", delta)
    brief["changes"].update(unchanged=0, resolved=1)
    write(out / "handoff.json", brief)
    write(copy, brief)
    check_cli(copy, out, False, previous)


def test_human_output_identifies_abi_without_numerical_difference(pair):
    pair.item()["stages"]["model_input"]["channels"] = "BGR"
    pair.prepare()
    stderr = invoke(
        pair.root, 1, "compare", *batch_args(pair.root), "--no-html", "-o", "cmp"
    ).stderr.decode()
    assert "输入约定违规" in stderr and "数值相等" in stderr and "cand=[ABI]" in stderr
    assert "输入超差 1" not in stderr
