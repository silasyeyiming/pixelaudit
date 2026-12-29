"""Q2: independent scalar checks over quantized inputs in logical pixel order."""

import math
import random

import numpy as np
import pytest
from test_protocol import Pair, load
from v55_contract import FILES, FRESH, HISTORY, answer, sample, save_prior, unavailable


def scalar(a, b, atol, rtol):
    """NCHW storage, exact f32-to-Python float conversion, no NumPy reductions."""
    assert a.shape == b.shape and a.dtype == b.dtype
    if a.dtype == np.uint8:
        atol = rtol = 0
    _, channels, height, width = a.shape
    changes, excess = [], []
    for y in range(height):
        for x in range(width):
            for c in range(channels):
                ref, val = float(a[0, c, y, x]), float(b[0, c, y, x])
                diff = abs(val - ref)
                assert math.isfinite(diff)
                if diff != 0:
                    changes.append((diff, [x, y, c]))
                if diff > atol + rtol * abs(ref):
                    excess.append([x, y, c])
    peak, where = max(changes, default=(0, None), key=lambda pair: pair[0])
    return {
        "nonzero_elements": len(changes),
        "over_tolerance_elements": len(excess),
        "over_tolerance_pixels": len({(x, y) for x, y, _ in excess}),
        "first_over_xyc": excess[0] if excess else None,
        "max_abs": peak,
        "max_at_xyc": where,
    }


def verify_pair(pair, a, b, *, contract_diff=False):
    pair.put("r", "model_input", a)
    pair.put("c", "model_input", b)
    pair.prepare()
    oracle = scalar(a, b, pair.policy["atol"], pair.policy["rtol"])
    rc = int(contract_diff or oracle["over_tolerance_elements"] > 0)
    short = answer(pair.root, rc, "compare", *FILES)
    row = sample(pair.root, rc, 1, "--expect", short["review_sha256"])
    assert short["focus"]["items"] == ([row] if rc else [])
    stage = row["current"]["model_input"]
    assert {k: stage[k] for k in oracle} == oracle
    assert 0 <= stage["over_tolerance_elements"] <= stage["nonzero_elements"] <= a.size
    report = load(pair.root / "audit/report.json")
    metrics = report["cases"][0]["stages"]["model_input"]["metrics"]
    assert metrics["different_elements"] == oracle["over_tolerance_elements"]
    assert metrics["different_pixels"] == oracle["over_tolerance_pixels"]
    assert metrics["max_abs"] == oracle["max_abs"]
    assert metrics["max_at_xyc"] == oracle["max_at_xyc"]
    return row


@pytest.mark.parametrize("negative", [True, False])
def test_signed_zero_and_identical_fast_path(tmp_path, negative):
    p = Pair(tmp_path)
    row = verify_pair(p, p.tensor(), p.tensor(-0.0 if negative else 0.0))
    assert row["current"]["model_input"]["nonzero_elements"] == 0


@pytest.mark.parametrize("rtol", [0.0, 2**-3])
@pytest.mark.parametrize("step", [-1, 0, 1])
def test_fp32_neighbors_and_strict_boundary(tmp_path, rtol, step):
    p = Pair(tmp_path)
    p.policy.update(atol=2**-20, rtol=rtol)
    a = p.tensor(0.5)
    b = a.copy()
    boundary = np.float32(0.5 + 2**-20 + rtol * 0.5)
    b[0, 2, 1, 3] = np.nextafter(boundary, np.float32(1 if step > 0 else 0)) if step else boundary
    row = verify_pair(p, a, b)
    current = row["current"]
    assert current["model_input"]["nonzero_elements"] == 1
    assert current["status"] == ("DIFF" if step > 0 else "PASS")


def test_tie_uses_logical_pixel_order_and_first_excess_is_not_peak(tmp_path):
    p = Pair(tmp_path)
    b = p.tensor()
    b[0, 2, 0, 2] = 0.125
    b[0, :, 1, 0] = [0.125, 0.25, 0.75]
    b[0, 0, 1, 1] = 0.75  # first peak in physical NCHW storage, second by logical pixel
    result = verify_pair(p, p.tensor(), b)["current"]["model_input"]
    assert result["first_over_xyc"] == [2, 0, 2]
    assert result["max_at_xyc"] == [0, 1, 2]
    assert result["over_tolerance_pixels"] == 3 and result["over_tolerance_elements"] == 5


def test_largest_absolute_difference_can_be_within_relative_tolerance(tmp_path):
    p = Pair(tmp_path)
    p.policy.update(atol=0.0, rtol=0.25)
    a, b = p.tensor(), p.tensor()
    a[0, 2, 0, 0] = 1
    b[0, 2, 0, 0] = 0.75  # exact relative boundary
    b[0, 1, 1, 0] = 0.125  # smaller difference but over zero reference threshold
    stage = verify_pair(p, a, b)["current"]["model_input"]
    assert stage["max_at_xyc"] == [0, 0, 2] and stage["first_over_xyc"] == [0, 1, 1]


def test_uint8_ignores_float_tolerance_even_on_nonconforming_input(tmp_path):
    p = Pair(tmp_path)
    p.policy.update(atol=1.0, rtol=1.0)
    a = np.full(p.tensor().shape, 254, dtype="|u1")
    b = a.copy()
    b[0, :, 0, 0] = [253, 255, 254]
    row = verify_pair(p, a, b, contract_diff=True)
    assert row["current"]["model_input"]["over_tolerance_elements"] == 2
    assert row["current"]["model_input"]["max_at_xyc"] == [0, 0, 0]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("both", [True, False])
def test_nonfinite_does_not_create_an_equal_or_zero_count(tmp_path, value, both):
    p = Pair(tmp_path)
    b = p.tensor()
    b[0, 1, 1, 3] = value
    if both:
        p.put("r", "model_input", b)
    p.put("c", "model_input", b)
    p.prepare()
    short = answer(tmp_path, 1, "compare", *FILES)
    (row,) = short["focus"]["items"]
    stage = row["current"]["model_input"]
    unavailable(stage, "NONFINITE")
    raw = load(tmp_path / "audit/report.json")["cases"][0]["stages"]["model_input"]
    assert raw["metrics"] is None and raw["cand_codes"] == ["NONFINITE"]
    assert raw["ref_codes"] == (["NONFINITE"] if both else [])
    assert sample(tmp_path, 1) == row


@pytest.mark.parametrize("value", [np.nextafter(np.float32(1), np.float32(2)), -0.125])
def test_identical_out_of_range_is_still_a_contract_violation(tmp_path, value):
    p = Pair(tmp_path)
    a = p.tensor(value)
    for side in ("r", "c"):
        p.put(side, "model_input", a)
    p.prepare()
    (row,) = answer(tmp_path, 1, "compare", *FILES)["focus"]["items"]
    assert row["current"]["final_input"] == "DIFF"
    unavailable(row["current"]["model_input"], "RANGE")
    assert sample(tmp_path, 1) == row
    stage = load(tmp_path / "audit/report.json")["cases"][0]["stages"]["model_input"]
    assert stage["ref_codes"] == stage["cand_codes"] == ["RANGE"]
    # The legacy report still describes the numeric comparison that actually took place.
    assert stage["metrics"]["different_elements"] == stage["metrics"]["max_abs"] == 0


def test_both_rounds_against_independent_seeded_scalar_oracle(tmp_path):
    rng = random.Random(582067)
    p = Pair(tmp_path, size=(17, 13))
    p.policy.update(atol=2**-19, rtol=0.037)
    a = p.tensor()
    for i in range(a.size):
        a.flat[i] = rng.random()
    p.put("r", "model_input", a)
    expected = {}
    for when in ("previous", "current"):
        b = a.copy()
        for i in range(b.size):
            step = rng.choice((0, 2**-23, 2**-20, 2**-17, 0.03125, -0.0625))
            b.flat[i] = min(1.0, max(0.0, float(a.flat[i]) + step))
        expected[when] = scalar(a, b, p.policy["atol"], p.policy["rtol"])
        p.put("c", "model_input", b)
        if when == "previous":
            save_prior(p)
    p.prepare()
    short = answer(tmp_path, 1, *FRESH)
    (row,) = short["focus"]["items"]
    assert row["change"] == "persistent"
    for when, expected_stage in expected.items():
        assert {k: row[when]["model_input"][k] for k in expected_stage} == expected_stage
    assert sample(tmp_path, 1, 1, *HISTORY) == row
