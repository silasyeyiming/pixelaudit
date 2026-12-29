"""Numerical oracles for optional, read-only explanations. No product imports."""

import numpy as np
import pytest
from test_protocol import Pair

from integration.public.assertions import agent, batch_args, invoke, parse, sha, views
from integration.public.numerics import cpu_half, half_oracle, padding_oracle


def exact_fields(actual, expected):
    assert {k: actual[k] for k in expected} == expected


def quick(root, a, b, status, *, atol=0, rtol=0, html=False):
    left, right = root / "left.npy", root / "right.npy"
    for f, data in ((left, a), (right, b)):
        np.save(f, data, allow_pickle=False)
    digests = [sha(f.read_bytes()) for f in (left, right)]
    args = [left, right, "--atol", atol, "--rtol", rtol]
    brief = agent(
        root, "diff", status, *args, "--explain", *(("-o", "result.html") if html else ())
    )
    assert set(brief["explain"]) == {"fp16"}
    assert [sha(f.read_bytes()) for f in (left, right)] == digests
    if html:
        (view,) = views(root / "result.html")
        assert view["agent"] == brief
        assert view["explain"]["fp16"] == brief["explain"]["fp16"]
        assert "padding" not in view["explain"]
        assert sha(view["explain_raw"].encode()) == brief["explain_sha256"]
        assert parse(view["explain_raw"]) == view["explain"]
        assert [view["explain"][s + "_sha256"] for s in ("ref", "cand")] == digests
    return brief["explain"]["fp16"]


def formal(p, status):
    p.prepare()
    out = p.root / "diagnosed"
    args = batch_args(p.root)
    brief = agent(p.root, "compare", status, *args, "--explain", "--sample", 1, "--out", out)
    raw = (out / "explain.json").read_bytes()
    doc = parse(raw)
    original = (out / "report.json").read_bytes()
    assert brief["explain_sha256"] == sha(raw)
    assert doc["format"] == "pixelaudit.explain/1"
    assert doc["report_sha256"] == brief["report_sha256"] == sha(original)
    assert (doc["scope"], doc["atol"], doc["rtol"]) == (
        "captured",
        p.policy["atol"],
        p.policy["rtol"],
    )
    (case,) = doc["cases"]
    assert case["sample"] == 1
    extended = brief["cases"][0]["explain"]
    assert extended == {k: case[k] for k in ("padding", "fp16")}
    (view,) = views(out / "index.html")
    assert view["explain"] == doc
    assert view["agent"] | view["handoffs"][0] == brief
    baseline = invoke(
        p.root, brief["exit_code"], "compare", *args, "-o", "original", "--json", "--no-html"
    )
    assert baseline.stdout == original
    assert not (p.root / "original" / "explain.json").exists()
    return extended


def test_unrequested_trials_do_not_enter_default_handoffs(tmp_path):
    p = Pair(tmp_path)
    a = p.put("r", "model_input", p.tensor(0.3))
    b = p.put("c", "model_input", cpu_half(p.tensor(0.3)))
    p.prepare()
    for cmd, args, out in (
        ("diff", [a, b], tmp_path / "plain.html"),
        ("compare", batch_args(tmp_path), tmp_path / "plain"),
    ):
        brief = agent(tmp_path, cmd, "DIFF", *args, "-o", out)
        (view,) = views(out if cmd == "diff" else out / "index.html")
        assert view["agent"] == brief
        assert "explain" not in view and "explain_raw" not in view
        assert not {"explain", "explain_note", "explain_sha256"}.intersection(brief)
        for patch in [brief, *view.get("handoffs", [])]:
            assert all("explain" not in item for item in patch.get("cases", []))
    assert not (tmp_path / "plain" / "explain.json").exists()


def test_all_finite_half_codes_and_rounding_boundaries(tmp_path):
    # Every finite magnitude, every adjacent midpoint, and the float32 neighbours
    # on either side of the midpoint. Include both signs, plus signed zero.
    exact = np.arange(0x7C00, dtype="<u2").view("<f2").astype("<f4")
    ties = (exact[1:] + exact[:-1]) / np.float32(2)
    x = np.concatenate(
        (
            exact,
            ties,
            np.nextafter(ties, -np.inf, dtype=np.float32),
            np.nextafter(ties, np.inf, dtype=np.float32),
        )
    )
    x = np.concatenate((x, -x))
    assert x.size == 253946
    a = np.pad(x, (0, 3 * 283 * 300 - x.size)).reshape(283, 300, 3)
    b = cpu_half(a)
    exact_fields(quick(tmp_path, a, b, "DIFF"), half_oracle(a, b))


@pytest.mark.parametrize("layout", ["HWC", "NHWC", "NCHW"])
@pytest.mark.parametrize(
    "kind", ["equal", "representable", "fit", "tiny", "residual", "tie", "relative"]
)
def test_fp16_projection_preserves_original_decision(tmp_path, layout, kind):
    a = np.full((2, 4, 3), 0.3, dtype="<f4")
    b = cpu_half(a)
    atol, rtol = 1e-5, 0
    if kind == "equal":
        b = a.copy()
    elif kind == "representable":
        a = b.copy()
        b[1, 2, 1] = 0.5
    elif kind == "tiny":
        b[1, 2, 1] = np.nextafter(b[1, 2, 1], np.float32(1))
    elif kind == "residual":
        b[1, 2, 1] += 0.25
    elif kind == "tie":
        b[0, 3, 2] += 0.25
        b[1, 0, 0] -= 0.25
    elif kind == "relative":
        # The rounded-reference band would incorrectly accept this residual.
        b[0, 0, 0] = 0.330051
        atol, rtol = 0, 0.1

    def physical(v):
        if layout == "HWC":
            return v
        return (v if layout == "NHWC" else v.transpose(2, 0, 1))[None].copy()

    expected = half_oracle(a, b, atol, rtol)
    result = quick(
        tmp_path,
        physical(a),
        physical(b),
        "DIFF" if expected["original_different_elements"] else "PASS",
        atol=atol,
        rtol=rtol,
        html=kind == "tiny",
    )
    exact_fields(result, expected)


@pytest.mark.parametrize(
    "value,reason",
    [(65520, "OVERFLOW"), (-65520, "OVERFLOW"), (np.inf, "NONFINITE"), (np.nan, "NONFINITE")],
)
def test_invalid_or_overflowing_input_never_returns_partial_statistics(tmp_path, value, reason):
    a = np.full((2, 4, 3), 0.3, dtype="<f4")
    b = cpu_half(a)
    a[-1, -1, -1] = value
    result = quick(tmp_path, a, b, "DIFF")
    assert result["status"] == "UNAVAILABLE" and result["reason"] == reason
    assert result["informative"] is False
    for k in (
        "total_elements",
        "original_different_elements",
        "converted_elements",
        "different_elements",
        "unequal_elements",
        "max_abs",
        "max_at_xyc",
        "first_at_xyc",
        "first_unequal_at_xyc",
    ):
        assert result[k] is None


def test_first_unequal_peak_and_first_violation_are_independent(tmp_path):
    a = np.full((2, 4, 3), 0.3, dtype="<f4")
    a[1, 0, 1] = 1024
    b = cpu_half(a)
    b[0, 1, 0] += 0.125  # inside the combined absolute and relative band
    b[0, 2, 2] += 0.5
    b[1, 0, 1] += 1.0  # largest raw residual is inside its relative band
    result = quick(tmp_path, a, b, "DIFF", atol=0.125, rtol=0.001)
    exact_fields(result, half_oracle(a, b, 0.125, 0.001))
    assert result["first_unequal_at_xyc"] == [1, 0, 0]
    assert result["first_at_xyc"] == [2, 0, 2]
    assert result["max_at_xyc"] == [0, 1, 1]


def test_only_reference_is_rounded_and_tolerance_boundary_is_inclusive(tmp_path):
    a = np.zeros((2, 4, 3), dtype="<f4")
    a[0, 0, 0] = np.nextafter(np.float32(65520), np.float32(0))
    b = cpu_half(a)
    b[0, 1, 1] = 65520  # finite candidate need not be representable in binary16
    b[0, 2, 2] = 0.125
    result = quick(tmp_path, a, b, "DIFF", atol=0.125)
    exact_fields(result, half_oracle(a, b, 0.125))
    assert result["unequal_elements"] == 2 and result["different_elements"] == 1


@pytest.mark.parametrize("kind", ["byte", "different_shapes", "different_layouts", "nonfinite"])
def test_invalid_trial_never_manufactures_a_precision_match(tmp_path, kind):
    a = np.zeros((2, 4, 3), dtype="<f4")
    b = a.copy()
    original, reason = "DIFF", "INCOMPATIBLE"
    if kind == "byte":
        a, b = a.astype("u1"), b.astype("u1")
        original = "PASS"
    elif kind == "different_shapes":
        b = b[:1]
    elif kind == "different_layouts":
        a, b = a[None], b.transpose(2, 0, 1)[None].copy()
    else:
        a[0, 0, 0] = 65520
        b[1, 3, 2] = np.nan
        reason = "NONFINITE"
    result = quick(tmp_path, a, b, original)
    assert result["status"] == "UNAVAILABLE" and result["reason"] == reason
    assert result["informative"] is False and result["max_abs"] is None


def test_optional_fp16_cannot_fill_a_missing_mandatory_capture(tmp_path):
    p = Pair(tmp_path)
    a = p.tensor(0.3)
    b = cpu_half(a)
    p.put("r", "model_input", a)
    p.put("c", "model_input", b)
    del p.item()["stages"]["decoded"]
    result = formal(p, "INCOMPLETE")
    exact_fields(
        result["fp16"], half_oracle(a[0].transpose(1, 2, 0), b[0].transpose(1, 2, 0), 1e-6)
    )


def canvas_pair(root, pads=(1, 2, 3, 1)):
    p = Pair(root, size=(9, 8))
    left, t, r, b = pads
    h, w = p.h - b - t, p.w - left - r
    content = np.arange(h * w * 3, dtype="u1").reshape(h, w, 3)
    arrays = []
    for side, color in (("r", [114, 48, 5]), ("c", [128, 48, 11])):
        image = p.image()
        image[:] = color
        image[t : t + h, left : left + w] = content
        p.item(side)["geometry"] = dict(pad_ltrb=pads, resized_wh=[w, h], evidence="observed")
        p.put(side, "resized", content)
        arrays.append(image)
    return p, *arrays


@pytest.mark.parametrize(
    "variant,status",
    [
        ("flat", "FILL_ONLY"),
        ("zero_sides", "FILL_ONLY"),
        ("only_right", "FILL_ONLY"),
        ("one_inside", "CONTENT_DIFF"),
        ("one_band", "BORDER_DIFF"),
        ("nonuniform", "BORDER_DIFF"),
        ("equal_pattern", "UNCHANGED"),
        ("constant_equal", "UNCHANGED"),
    ],
)
def test_padding_classification_and_unique_corner_accounting(tmp_path, variant, status):
    pads = {"zero_sides": (0, 2, 0, 1), "only_right": (0, 0, 1, 0)}.get(variant, (1, 2, 3, 1))
    p, a, b = canvas_pair(tmp_path, pads)
    if variant == "one_inside":
        b[4, 3, 2] ^= 1
    elif variant == "one_band":
        b[pads[1] :] = a[pads[1] :]
    elif variant == "nonuniform":
        b[0, 0] = [2, 3, 4]
    elif variant in {"equal_pattern", "constant_equal"}:
        if variant == "equal_pattern":
            a[0, 1, 2] ^= 1
        b = a.copy()
    p.put("r", "letterbox", a)
    p.put("c", "letterbox", b)
    result = formal(p, "PASS" if status == "UNCHANGED" else "DIFF")["padding"]
    assert result["status"] == status and result["reason"] is None
    regions, ref, cand = padding_oracle(a, b, pads)
    for key, facts in regions.items():
        exact_fields(result["regions"][key], facts)
    assert (result["ref_fill_bgr"], result["cand_fill_bgr"]) == (ref, cand)


@pytest.mark.parametrize(
    "problem,reason",
    [
        ("source", "SOURCE_MISMATCH"),
        ("missing", "GEOMETRY_MISSING"),
        ("derived", "GEOMETRY_MISSING"),
        ("shift", "GEOMETRY_MISMATCH"),
        ("invalid", "GEOMETRY_INVALID"),
        ("mode", "SKIP"),
        ("no_file", "MISSING"),
        ("abi", "INCOMPATIBLE"),
    ],
)
def test_geometry_evidence_is_required_for_padding(tmp_path, problem, reason):
    p, a, b = canvas_pair(tmp_path)
    p.put("r", "letterbox", a)
    p.put("c", "letterbox", b)
    original = "INCOMPLETE"
    if problem == "source":
        p.item()["source_sha256"] = sha(b"not the same input")
    elif problem == "missing":
        del p.item()["geometry"]
    elif problem == "derived":
        p.item()["geometry"]["evidence"] = "derived"
    elif problem == "shift":
        p.item()["geometry"]["pad_ltrb"] = [2, 2, 2, 1]
        original = "DIFF"
    elif problem == "invalid":
        p.item()["geometry"]["pad_ltrb"] = [0, 2, 3, 1]
    elif problem == "mode":
        p.policy["mode"] = "input"
        original = "PASS"
    elif problem == "no_file":
        del p.item()["stages"]["letterbox"]
    elif problem == "abi":
        p.item()["stages"]["letterbox"]["channels"] = "RGB"
        p.item()["stages"]["model_input"]["channels"] = "BGR"
        original = "DIFF"
    result = formal(p, original)
    pad = result["padding"]
    assert pad["status"] == "UNAVAILABLE" and pad["reason"] == reason
    assert pad["regions"] is None
    assert pad["ref_fill_bgr"] is None and pad["cand_fill_bgr"] is None
    if problem in {"source", "abi"}:
        assert result["fp16"]["status"] == "UNAVAILABLE" and result["fp16"]["reason"] == reason


def test_no_padding_cannot_be_misdiagnosed_from_a_flat_edge(tmp_path):
    p = Pair(tmp_path)
    b = p.image()
    b[0, :] = 99
    p.put("c", "letterbox", b)
    result = formal(p, "DIFF")["padding"]
    assert result["status"] == "NOT_APPLICABLE"
    assert result["reason"] is None and result["regions"] is None


def test_byte_explanations_use_effective_rule_and_keep_original_request(tmp_path):
    ref = np.zeros((2, 4, 3), dtype="u1")
    cand = ref.copy()
    cand[0, 3, 1] = 1
    trial = quick(tmp_path, ref, cand, "DIFF", atol=255, rtol=0.125, html=True)
    assert trial["status"] == "UNAVAILABLE"
    (view,) = views(tmp_path / "result.html")
    for item in (view["agent"], view["explain"], parse(view["explain_raw"])):
        assert item["atol"] == item["rtol"] == 0
    args = ["diff", "left.npy", "right.npy", "--atol", "255", "--rtol", "0.125", "--json"]
    original = invoke(tmp_path, 1, *args).stdout
    actual = invoke(tmp_path, 1, *args, "--explain").stdout
    assert original == actual
    assert parse(original)["atol"] == 255 and parse(original)["rtol"] == 0.125
    assert sha(original) == view["explain"]["report_sha256"] == view["agent"]["report_sha256"]
    assert view["agent"]["metrics"]["different_elements"] == 1
