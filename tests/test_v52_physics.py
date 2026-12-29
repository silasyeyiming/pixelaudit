"""An authentic digest cannot make impossible stage measurements consistent."""

import json
import subprocess
import sys

import numpy as np
import pytest
from test_protocol import ROOT, Pair, invoke, load, write

from integration.public.assertions import batch_args


def handoff(path, out, old, accepted):
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            ROOT / "examples/verify_handoff.py",
            path,
            out,
            "--previous",
            old,
        ],
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == (0 if accepted else 2)
    if accepted:
        result = json.loads(proc.stdout)
        assert result["binding"] == "MATCH" and result["history"]
    else:
        assert not proc.stdout


@pytest.mark.parametrize("consumer", ["recheck", "inspect", "handoff"])
@pytest.mark.parametrize(
    "stage,bad_peak", [("model_input", 2.0), ("decoded", 300.0), ("decoded", 0.125)]
)
def test_impossible_previous_peak_cannot_support_recovery(tmp_path, stage, bad_peak, consumer):
    p = Pair(tmp_path)
    data = p.tensor if stage == "model_input" else p.image
    p.put("c", stage, data(1 if stage == "model_input" else 255))
    p.check(1)
    old = p.out / "report.json"
    before = load(old)
    d = before["cases"][0]["stages"][stage]
    assert d["codes"] == ["VALUE"] and not d["ref_codes"] and not d["cand_codes"]

    # Each element differs by the same amount. Replacing both the mean and
    # peak preserves their relationship and the old number of violations.
    d["metrics"].update(max_abs=bad_peak, mean_abs=bad_peak)
    invalid = tmp_path / "impossible.json"
    digest = write(invalid, before)
    p.runs["c"]["run_id"] = "fixed"
    p.put("c", stage, data())
    p.prepare()
    out = tmp_path / "current"
    raw = invoke(0, "recheck", *batch_args(tmp_path, old), "--agent", "--no-html", "-o", out)
    brief = tmp_path / "submitted.json"
    brief.write_bytes(raw.stdout)
    assert load(brief)["changes"]["resolved"] == 1

    if consumer == "recheck":
        assert b"BASELINE_CHANGED" in p.check(2, old=invalid, invalid=True)
        return
    if consumer == "inspect":
        valid = json.loads(invoke(0, "inspect", out, "--previous", old, "--agent").stdout)
        assert valid["history"] == "VERIFIED" and valid["changes"]["resolved"] == 1
    else:
        handoff(brief, out, old, True)

    # Re-bind all dependent documents, so a stale hash alone cannot reject this.
    changes = load(out / "changes.json")
    changes["previous_sha256"] = digest
    changes_hash = write(out / "changes.json", changes)
    for path in (out / "review.json", out / "handoff.json", brief):
        doc = load(path)
        doc.update(previous_sha256=digest, changes_sha256=changes_hash)
        write(path, doc)
    if consumer == "inspect":
        result = json.loads(invoke(2, "inspect", out, "--previous", invalid, "--agent").stdout)
        assert result["read_status"] == "ERROR" and result["history"] == "UNVERIFIED"
        assert result["status"] is None and "changes" not in result
    else:
        handoff(brief, out, invalid, False)


@pytest.mark.parametrize("stage", ["model_input", "decoded"])
def test_two_nonstandard_arrays_can_still_have_real_measurements(tmp_path, stage):
    p = Pair(tmp_path)
    if stage == "model_input":
        data = p.tensor().astype(np.uint8)
        peak = 200
    else:
        data = p.image().astype("<f4")
        peak = 0.125
    p.put("r", stage, data)
    p.put("c", stage, np.full_like(data, peak))
    original = p.check(1)[0]["stages"][stage]
    assert original["ref_codes"] == original["cand_codes"] == ["ABI"]
    assert original["metrics"]["max_abs"] == peak
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "again"
    p.put("c", stage, data)
    p.check(1, old=old)
    result = json.loads(invoke(1, "inspect", p.out, "--previous", old, "--agent").stdout)
    assert result["history"] == "VERIFIED" and result["changes"]["persistent"] == 1


@pytest.mark.parametrize("side", ["r", "c"])
def test_wrong_source_is_not_local_to_one_stage(tmp_path, side):
    p = Pair(tmp_path)
    p.check(0)
    good = p.out
    p.item(side)["source_sha256"] = "3" * 64
    c = p.check(2)[0]
    assert all(s["metrics"] is None for s in c["stages"].values())
    out = p.out
    valid = json.loads(invoke(2, "inspect", out, "--agent").stdout)
    assert valid["read_status"] == "OK" and valid["status"] == "INCOMPLETE"

    # Reinsert one real decoded comparison while leaving the same source
    # quarantined on the other stages. All attachment checks still agree.
    report = load(out / "report.json")
    review = load(out / "review.json")
    audit = load(out / "attachments.json")
    for name, doc in (("report", report), ("review", review)):
        s = load(good / (name + ".json"))["cases"][0]["stages"]["decoded"]
        doc["cases"][0]["stages"]["decoded"] = s
    review["report_sha256"] = audit["report_sha256"] = write(out / "report.json", report)
    review["attachments_sha256"] = write(out / "attachments.json", audit)
    write(out / "review.json", review)
    result = json.loads(invoke(2, "inspect", out, "--agent", "--all").stdout)
    assert result["read_status"] == "ERROR" and result["integrity"] == "UNVERIFIED"
    assert result["source_exit_code"] is None and "cases" not in result
