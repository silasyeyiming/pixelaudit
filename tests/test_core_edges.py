"""Regression probes for independent site evidence and history consistency."""

import numpy as np
import pytest
from PIL import Image
from test_protocol import Pair, invoke, load, sha, write


@pytest.mark.parametrize("valid", ["r", "c"])
@pytest.mark.parametrize("cause", ["CASE_SET", "SOURCE_MISMATCH"])
def test_unpaired_facts_survive_invalid_peer(tmp_path, valid, cause):
    p = Pair(tmp_path, ("a", "b"))
    other = "c" if valid == "r" else "r"
    if cause == "CASE_SET":
        p.runs[other]["cases"].pop(0)
    else:
        p.item(other)["source_sha256"] = sha(b"other")
    x = p.tensor()
    x[0, 0, 0, :2] = [np.nan, 2.0]
    p.put(valid, "model_input", x, index=0)
    a, b = p.check(2)
    assert a["first_diff"] == "model_input" and b["status"] == "PASS"
    stage = a["stages"]["model_input"]
    assert stage["status"] == "INCOMPLETE" and stage["metrics"] is None
    valid_codes = "ref_codes" if valid == "r" else "cand_codes"
    assert stage[valid_codes] == ["NONFINITE", "RANGE"]
    assert stage["codes"] == [cause, "NONFINITE", "RANGE"]
    analysis = load(p.out / "analysis.json")
    assert analysis["cases"]["a"] == {}
    assert analysis["summary"]["incomplete_with_diff"] == analysis["summary"]["input_diff"] == 1


@pytest.mark.parametrize("stage", ["decoded", "resized", "letterbox"])
def test_inactive_stage_does_not_classify_unpaired_facts(tmp_path, stage):
    p = Pair(tmp_path)
    p.policy["mode"] = "input"
    p.item("r")["source_sha256"] = sha(b"other")
    p.put("c", stage, p.image().astype("<f4") + np.float32(np.inf))
    a = p.check(2)[0]
    assert a["first_diff"] is None and a["stages"][stage]["codes"] == ["SOURCE_MISMATCH"]
    assert load(p.out / "analysis.json")["summary"]["input_diff"] == 0


@pytest.mark.parametrize("mutation", ["canvas", "peak", "physical"])
def test_abi_difference_does_not_hide_impossible_history(tmp_path, mutation):
    p = Pair(tmp_path, size=(7, 5))
    p.put("c", "letterbox", p.image(1), channels="RGB")
    if mutation == "physical":
        p.put("c", "model_input", p.image().astype("<f4")[None], layout="NHWC")
    p.check(1)
    old = p.out / "report.json"
    report = load(old)
    case = report["cases"][0]
    if mutation == "canvas":
        case["cand_geometry"]["pad_ltrb"][1] += 1
        case["stages"]["letterbox"]["codes"].insert(1, "GEOMETRY")
    elif mutation == "peak":
        case["stages"]["letterbox"]["metrics"]["max_at_xyc"] = [7, 4, 0]
    else:
        case["stages"]["model_input"]["cand_shape"] = [1, 5, 7, 4]
    write(old, report)
    p.runs["c"]["run_id"] = "fresh"
    p.put("c", "letterbox", p.image())
    p.put("c", "model_input", p.tensor())
    assert b"BASELINE_CHANGED" in p.check(2, old=old, invalid=True)


@pytest.mark.parametrize(("layout", "size"), [("NHWC", (7, 3)), ("NCHW", (3, 7))])
@pytest.mark.parametrize("key", ["letterbox", "resized"])
def test_ambiguous_shape_respects_observed_geometry(tmp_path, layout, size, key):
    p = Pair(tmp_path, size=size)
    for side in ["r", "c"]:
        a = np.zeros((1, 3, 7, 3), np.uint8)
        if side == "c":
            a[0, -1, -1, -1] = 1
        p.put(side, key, a, layout=layout)
    stage = p.check(1)[0]["stages"][key]
    assert stage["metrics"]["max_at_xyc"] == [p.w - 1, p.h - 1, 2]
    previous = p.out / "report.json"
    p.runs["c"]["run_id"] = "new"
    p.check(1, old=previous)
    assert p.changes["cases"][0]["change"] == "persistent"
    # Reversing the layout makes the peak fit the physical shape but not
    # the only orientation consistent with observed geometry.
    report = load(previous)
    metric = report["cases"][0]["stages"][key]["metrics"]
    metric["max_at_xyc"] = [p.h - 1, p.w - 1, 2]
    write(previous, report)
    assert b"BASELINE_CHANGED" in p.check(2, old=previous, invalid=True)


@pytest.mark.parametrize("key", ["letterbox", "resized"])
def test_incompatible_observed_orientations_cannot_have_metrics(tmp_path, key):
    p = Pair(tmp_path, size=(7, 3))
    p.item("c")["geometry"]["resized_wh"] = [3, 7]
    for stage in ("resized", "letterbox"):
        for side, layout in [("r", "NHWC"), ("c", "NCHW")]:
            p.put(side, stage, np.zeros((1, 3, 7, 3), np.uint8), layout=layout)
    stages = p.check(1)[0]["stages"]
    assert stages[key]["metrics"] is None
    previous = p.out / "report.json"
    p.runs["c"]["run_id"] = "fresh"
    p.check(1, old=previous)
    # Even an all-zero difference would require a shared layout.
    report = load(previous)
    report["cases"][0]["stages"][key]["metrics"] = stages["decoded"]["metrics"]
    write(previous, report)
    assert b"BASELINE_CHANGED" in p.check(2, old=previous, invalid=True)


def test_preflight_at_single_pixel_npy_limit(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    Image.new("RGB", (1, 1)).save(images / "one.png")
    # Both FP32 payloads fit. The second exceeds the cap only with its v1 header.
    last = (256 * 1024**2 - 128) // 12
    for width, height, rc in [(6337, 3530, 0), (7711, 2901, 2)]:
        assert width * height == last + (rc == 2)
        out = tmp_path / f"spec-{width}"
        run = invoke(
            rc, "init", "--images", images, "--out", out, "--width", width, "--height", height
        )
        if rc:
            assert not out.exists() and b"LIMIT" in run.stderr
        else:
            assert load(out / "capacity.json")["input_file_bytes"] == 12 * last + 128
