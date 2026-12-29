"""Cross-check old input statistics even after all external hashes are rebound."""

import json

import pytest
from test_protocol import Pair, invoke, load, write
from test_v52_physics import handoff

from integration.public.assertions import batch_args


@pytest.mark.parametrize("consumer", ["recheck", "inspect", "handoff"])
@pytest.mark.parametrize(
    "kind",
    [
        "one_peak",
        "candidate_range",
        "below_floor",
        "relative",
        "exact_limit",
        "zero_pixels",
        "too_many_pixels",
        "missing_peak",
        "outside_image",
        "outside_channels",
        "sub_float32",
    ],
)
def test_impossible_input_statistics_cannot_establish_recovery(tmp_path, kind, consumer):
    p = Pair(tmp_path, size=(160, 128))
    p.policy.update(atol=1e-5, rtol=0.125 if kind == "relative" else 0.0)
    if kind == "sub_float32":
        p.policy["atol"] = 0
    reference = p.tensor(int(kind == "relative"))
    candidate = reference.copy()
    candidate.flat[0] = -1e-6 if kind == "candidate_range" else 0.5
    if kind == "below_floor":
        candidate[:] = 0.5
    p.put("r", "model_input", reference)
    p.put("c", "model_input", candidate)
    p.check(1)
    old = p.out / "report.json"
    before = load(old)
    m = before["cases"][0]["stages"]["model_input"]["metrics"]
    if kind in ("one_peak", "relative"):
        # Only one of 61,440 elements exceeded the tolerance.
        assert m["different_elements"] == 1
        m["mean_abs"] = m["max_abs"]
    elif kind == "exact_limit":
        assert m["different_elements"] == 1
        m.update(max_abs=p.policy["atol"], mean_abs=p.policy["atol"] / reference.size)
    elif kind in ("zero_pixels", "too_many_pixels"):
        assert m["different_elements"] == 1
        m["different_pixels"] = 0 if kind == "zero_pixels" else 2
    elif kind == "missing_peak":
        m["max_at_xyc"] = None
    elif kind == "outside_image":
        m["max_at_xyc"] = [0, p.h, 0]
    elif kind == "outside_channels":
        m["max_at_xyc"] = [0, 0, 3]
    elif kind == "sub_float32":
        m.update(max_abs=2.0**-150, mean_abs=2.0**-150 / reference.size)
    else:
        # A range violation with zero numerical differences cannot hide a
        # large peak. Conversely, every violation must exceed at least atol.
        assert m["different_elements"] == (0 if kind == "candidate_range" else reference.size)
        m.update(max_abs=0.5, mean_abs=0.5 / reference.size)
    invalid = tmp_path / "invalid.json"
    old_hash = write(invalid, before)
    p.runs["c"]["run_id"] = "fixed"
    p.put("c", "model_input", reference)
    if consumer == "recheck":
        assert b"BASELINE_CHANGED" in p.check(2, old=invalid, invalid=True)
        return

    p.prepare()
    out = tmp_path / "new"
    brief = tmp_path / "received.json"
    result = invoke(0, "recheck", *batch_args(tmp_path, old), "--agent", "--no-html", "-o", out)
    brief.write_bytes(result.stdout)
    handoff(brief, out, old, True)
    delta = load(out / "changes.json")
    delta["previous_sha256"] = old_hash
    digest = write(out / "changes.json", delta)
    for path in [out / "review.json", out / "handoff.json", brief]:
        doc = load(path)
        doc.update(previous_sha256=old_hash, changes_sha256=digest)
        write(path, doc)
    if consumer == "inspect":
        j = json.loads(invoke(2, "inspect", out, "--previous", invalid, "--agent").stdout)
        assert j["read_status"] == "ERROR" and j["history"] == "UNVERIFIED"
    else:
        handoff(brief, out, invalid, False)


@pytest.mark.parametrize("field", ["format", "report_sha256"])
def test_previous_index_must_match_if_present(tmp_path, field):
    p = Pair(tmp_path)
    p.check(0)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "again"
    p.prepare()
    out = tmp_path / "new"
    brief = tmp_path / "received.json"
    result = invoke(0, "recheck", *batch_args(tmp_path, old), "--agent", "--no-html", "-o", out)
    brief.write_bytes(result.stdout)
    handoff(brief, out, old, True)

    # A detached, byte-identical report remains usable without an index.
    detached = tmp_path / "report.json"
    detached.write_bytes(old.read_bytes())
    handoff(brief, out, detached, True)
    invoke(0, "inspect", out, "--previous", detached, "--agent")

    index = old.with_name("review.json")
    doc = load(index)
    doc[field] = "0" * 64
    write(index, doc)
    handoff(brief, out, old, False)
    j = json.loads(invoke(2, "inspect", out, "--previous", old, "--agent").stdout)
    assert j["read_status"] == "ERROR" and j["history"] == "UNVERIFIED"
    assert b"BASELINE_CHANGED" in p.check(2, old=old, invalid=True)


@pytest.mark.parametrize("layout", ["NCHW", "NHWC"])
def test_ambiguous_nonstandard_layout_accepts_real_peak(tmp_path, layout):
    # [1,3,5,3] can encode either layout. The far corner differs in each.
    p = Pair(tmp_path, size=(5, 3) if layout == "NHWC" else (3, 5))
    data = p.tensor() if layout == "NCHW" else p.image()[None].astype("<f4")
    candidate = data.copy()
    candidate.flat[-1] = 0.5
    for side, array in (("r", data), ("c", candidate)):
        p.put(side, "model_input", array, layout=layout, channels="BGR")
    stage = p.check(1)[0]["stages"]["model_input"]
    assert stage["ref_codes"] == stage["cand_codes"] == ["ABI"]
    assert stage["metrics"]["max_at_xyc"] == [p.w - 1, p.h - 1, 2]
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "again"
    p.prepare()
    out = tmp_path / "new"
    brief = tmp_path / "received.json"
    result = invoke(1, "recheck", *batch_args(tmp_path, old), "--agent", "--no-html", "-o", out)
    brief.write_bytes(result.stdout)
    handoff(brief, out, old, True)
    invoke(1, "inspect", out, "--previous", old, "--agent")


@pytest.mark.parametrize(
    "ref,cand,atol,rtol,expected",
    [
        (1.0, 0.875, 0.0, 0.125, 0),  # exact relative threshold
        (1.0, 1.125, 0.125, 0.0, 1),  # candidate out of range, at tolerance
        (2.0, 1.0, 0.0, 0.5, 1),  # out-of-range reference controls rtol
        (2.0**120, 2.0**119, 0.0, 0.5, 1),
        (-(2.0**120), 2.0**120, 0.0, 0.0, 1),  # high-dynamic-range mean
        (0.0, 2.0**-149, 0.0, 0.0, 1),
    ],
)
def test_real_boundary_inputs_remain_readable(tmp_path, ref, cand, atol, rtol, expected):
    p = Pair(tmp_path)
    p.policy.update(atol=atol, rtol=rtol)
    p.put("r", "model_input", p.tensor(ref))
    p.put("c", "model_input", p.tensor(cand))
    p.check(expected)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "new"
    p.prepare()
    out = tmp_path / "new"
    result = invoke(
        expected, "recheck", *batch_args(tmp_path, old), "--agent", "--no-html", "-o", out
    )
    brief = tmp_path / "received.json"
    brief.write_bytes(result.stdout)
    handoff(brief, out, old, True)
    j = json.loads(invoke(expected, "inspect", out, "--previous", old, "--agent").stdout)
    assert j["history"] == "VERIFIED"
