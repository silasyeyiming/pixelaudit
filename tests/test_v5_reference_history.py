"""Protocol 1 recheck must preserve independently verifiable reference facts."""

from copy import deepcopy

import numpy as np
import pytest
from test_protocol import Pair, load, sha

from integration.public.assertions import agent, batch_args

FAULTS = ("ABI", "RANGE", "NONFINITE", "SHAPE")


def fault(p, side, code):
    if code == "SHAPE":
        p.put(side, "decoded", p.image()[:-1], index=0)
        return "decoded"
    if code == "ABI":
        p.item(side)["stages"]["model_input"]["channels"] = "BGR"
    else:
        p.put(side, "model_input", p.tensor({"RANGE": 1.125, "NONFINITE": np.nan}[code]), index=0)
    return "model_input"


def reject_splice(p):
    old = p.out / "report.json"
    raw = old.read_bytes()
    old_hash = load(old)["ref_sha256"].encode()
    p.runs["c"]["run_id"] = "new"
    p.prepare()
    current_hash = sha((p.root / "r/run.json").read_bytes()).encode()
    assert old_hash != current_hash and raw.count(old_hash) == 1
    # Change only this field, retaining the exact old measurements and serialization.
    mixed = p.root / "spliced.json"
    mixed.write_bytes(raw.replace(old_hash, current_hash))
    assert b"BASELINE_CHANGED" in p.check(2, old=old, invalid=True)
    target = p.root / "recheck"
    agent(
        p.root,
        "recheck",
        "ERROR",
        *batch_args(p.root, mixed),
        "--out",
        target,
        "--no-html",
        "--explain",
        error="BASELINE_CHANGED",
    )
    assert not target.exists()


@pytest.mark.parametrize("code", FAULTS)
def test_reference_fault_cannot_be_cleared_by_replacing_digest(tmp_path, code):
    p = Pair(tmp_path, ids=("z", "a"))
    clean = deepcopy(p.runs["r"])
    stage = fault(p, "r", code)
    normal, bad = p.check(1)
    assert normal["status"] == "PASS" and code in bad["stages"][stage]["ref_codes"]
    p.runs["r"] = clean
    reject_splice(p)


def test_new_reference_fault_is_not_a_new_candidate_failure(tmp_path):
    p = Pair(tmp_path)
    p.check(0)
    fault(p, "r", "ABI")
    reject_splice(p)


def test_identical_physical_shape_can_hide_changed_reference_extent(tmp_path):
    p = Pair(tmp_path, size=(5, 3))
    # Both layouts admit [1,3,5,3], only NHWC matches the original's 5x3.
    p.put("r", "decoded", p.image()[None], layout="NCHW")
    before = p.check(1)[0]["stages"]["decoded"]
    assert set(before["ref_codes"]) == {"ABI", "SHAPE"}
    p.item("r")["stages"]["decoded"]["layout"] = "NHWC"
    reject_splice(p)


@pytest.mark.parametrize("code", FAULTS)
@pytest.mark.parametrize("side,expected", [("r", "persistent"), ("c", "resolved")])
def test_repair_only_on_candidate_side(tmp_path, code, side, expected):
    p = Pair(tmp_path)
    clean = deepcopy(p.runs["c"])
    fault(p, side, code)
    p.check(1)
    previous = p.out / "report.json"
    p.runs["c"] = clean
    p.runs["c"]["run_id"] = "new"
    p.check(1 if side == "r" else 0, old=previous)
    assert p.changes["cases"][0]["change"] == expected


@pytest.mark.parametrize("cause", ["MISSING", "SOURCE_MISMATCH"])
def test_missing_candidate_does_not_erase_reference_fault(tmp_path, cause):
    p = Pair(tmp_path)
    fault(p, "r", "RANGE")
    p.check(1)
    p.runs["c"]["run_id"] = "new"
    if cause == "MISSING":
        del p.item()["stages"]["model_input"]
    else:
        p.item()["source_sha256"] = sha(b"wrong original")
    row = p.check(2, old=p.out / "report.json")[0]
    stage = row["stages"]["model_input"]
    assert cause in stage["codes"] and stage["ref_codes"] == ["RANGE"]
    assert stage["metrics"] is None and p.changes["cases"][0]["change"] == "unverified"


@pytest.mark.parametrize("missing", ["r", "c", "rc"])
def test_skipped_optional_resized_has_no_reference_verdict(tmp_path, missing):
    p = Pair(tmp_path)
    for side in missing:
        del p.item(side)["stages"]["resized"]
    fault(p, "c", "ABI")
    old = p.check(1)[0]["stages"]["resized"]
    assert old["status"] == "SKIP" and old["ref_codes"] == []
    assert (old["ref_shape"] is None) == ("r" in missing)
    p.item()["stages"]["model_input"]["channels"] = "RGB"
    p.runs["c"]["run_id"] = "new"
    p.check(0, old=p.out / "report.json")
    assert p.changes["cases"][0]["change"] == "resolved"
