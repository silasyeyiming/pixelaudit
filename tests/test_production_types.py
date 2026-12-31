"""Physical NPY types, exact code comparisons and declared input bounds."""

import json

import numpy as np
import pytest
from test_policy_inputs import audit, config
from test_protocol import Pair, invoke, load, sha, validate


def diff_html(root, code, left, right, *more):
    page = root / "audit.html"
    invoke(code, "diff", left, right, "-o", page, "--preview", "local", *more, cwd=root)
    payload = (
        page.read_text().split('id="payload" type="application/json">')[1].split("</script>")[0]
    )
    return json.loads(json.loads(payload)[0]["raw"])


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_new_supported_hwc_requires_current_preflight(tmp_path, dtype):
    path = tmp_path / "raw.npy"
    np.save(path, np.ones((4, 6, 3), dtype=dtype))
    info = invoke(0, "preflight", "diff", path, path).stdout.decode()
    assert dtype in info and sha(path.read_bytes()) in info
    old = invoke(2, "preflight", "diff", path, path, "--answer=3")
    assert json.loads(old.stdout)["error"]["reason"] == "EXTENDED_POLICY"
    assert diff_html(tmp_path, 0, path, path)["result"]["metrics"]["max_abs"] == 0


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_native_inputs_preserve_codes(tmp_path, dtype):
    a = np.zeros((1, 3, 4, 5), dtype=dtype)
    b = a.copy()
    if dtype == "<f2":
        a[:, 0, 0, 0] = -0.0
        a[:, 1, 1, 1] = b[:, 1, 1, 1] = 65504
        b[:, 2, 3, 1] = np.finfo("f2").smallest_subnormal
        peak = 2.0**-24
    else:
        a[:, 2, 3, 1] = -128
        b[:, 2, 3, 1] = 127
        peak = 255.0
    for path, array in [("a", a), ("b", b)]:
        np.save(tmp_path / path, array)
        invoke(0, "diff", path + ".npy", path + ".npy", cwd=tmp_path)
    doc = diff_html(tmp_path, 1, "a.npy", "b.npy")
    assert doc["ref_dtype"] == doc["cand_dtype"] == dtype
    assert doc["result"]["metrics"]["different_pixels"] == 1
    assert doc["result"]["metrics"]["max_abs"] == peak
    assert doc["first_at_xyc"] == [1, 3, 2]


def fixture(root, dtype, layout="NCHW", value=0, quantization=None):
    p = Pair(root)
    limits = (-128, 127) if dtype == "|i1" else (-65504, 65504)
    config(p, layout, limits)
    spec = p.policy["model_input"]
    spec["dtype"] = dtype
    p.policy.update(atol=0, rtol=0)
    if quantization is not None:
        spec["quantization"] = quantization
    for side in ("r", "c"):
        a = p.tensor(value).astype(dtype)
        if layout == "NHWC":
            a = a.transpose(0, 2, 3, 1).copy()
        p.put(side, "model_input", a, layout=layout)
        if quantization is not None:
            p.item(side)["stages"]["model_input"]["quantization"] = quantization
    return p


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
@pytest.mark.parametrize("layout", ["NCHW", "NHWC"])
def test_native_archive_recheck(tmp_path, dtype, layout):
    p = fixture(tmp_path, dtype, layout)
    raw = np.zeros((4, 5, 3), dtype=dtype)
    raw[0, 4, 2] = np.finfo("<f2").smallest_subnormal if dtype == "<f2" else -128
    p.put(
        "c",
        "model_input",
        raw[None] if layout == "NHWC" else raw.transpose(2, 0, 1)[None].copy(),
        layout=layout,
    )
    row = audit(p, 1, more=("--preview", "local"))
    assert row["metrics"]["max_abs"] == abs(float(raw[0, 4, 2]))
    assert row["metrics"]["max_at_xyc"] == [4, 0, 2]
    assert row["codes"] == ["VALUE"]
    prior = p.out / "report.json"
    validate("run", load(p.root / "r/run.json"))
    doc = load(p.out / "evidence.json")
    validate("evidence-v2", doc)
    assert doc["cases"][0]["current"]["model_input"]["ref"]["dtype"] == dtype
    assert load(p.out / "explain.json")["cases"][0]["fp16"]["reason"] == "INCOMPATIBLE"
    p.runs["c"]["run_id"] = "fixed"
    raw.fill(0)
    p.put(
        "c",
        "model_input",
        raw[None] if layout == "NHWC" else raw.transpose(2, 0, 1)[None].copy(),
        layout=layout,
    )
    assert audit(p, 0, previous=prior)["metrics"]["different_pixels"] == 0
    assert load(p.out / "changes.json")["cases"][0]["change"] == "resolved"


@pytest.mark.parametrize("v", [np.inf, -np.inf, np.nan])
def test_binary16_nonfinite_identical_payload(tmp_path, v):
    p = fixture(tmp_path, "<f2", value=v)
    row = audit(p, 1)
    assert row["metrics"] is None
    assert row["ref_codes"] == row["cand_codes"] == ["NONFINITE"]


def test_binary16_relative_tolerance_and_extremes(tmp_path):
    p = fixture(tmp_path, "<f2", value=-2)
    p.policy["rtol"] = 0.1
    p.put("c", "model_input", p.tensor(-1.85).astype("<f2"))
    row = audit(p, 0)
    assert row["metrics"]["max_abs"] == abs(float(np.float16(-1.85)) + 2)
    p.put("c", "model_input", p.tensor(65504).astype("<f2"))
    p.put("r", "model_input", p.tensor(-65504).astype("<f2"))
    assert audit(p, 1)["metrics"]["max_abs"] == 131008


@pytest.mark.parametrize("dtype,other", [("<f2", "<f4"), ("|i1", "|u1"), ("<f2", "|i1")])
def test_cross_dtype_is_not_compared(tmp_path, dtype, other):
    p = fixture(tmp_path, dtype)
    b = p.put("c", "model_input", p.tensor().astype(other))
    row = audit(p, 1)
    assert row["metrics"] is None and row["cand_codes"] == ["ABI"]
    a = p.root / "r" / p.item("r")["stages"]["model_input"]["file"]
    doc = diff_html(tmp_path, 1, a, b)
    assert doc["result"]["metrics"] is None and doc["result"]["codes"] == ["ABI"]


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_shortcut_and_single_side_range(tmp_path, dtype):
    p = fixture(tmp_path, dtype, value=-4)
    p.policy["model_input"]["value_range"] = [-3, 3]
    row = audit(p, 1)
    assert row["ref_codes"] == row["cand_codes"] == ["RANGE"]
    assert row["metrics"]["different_pixels"] == 0
    del p.item("c")["stages"]["model_input"]
    row = audit(p, 2)
    assert row["ref_codes"] == ["RANGE"] and row["cand_codes"] == ["MISSING"]
    assert row["metrics"] is None


@pytest.mark.parametrize(
    "q",
    [
        {"scale": 0, "zero_point": 1},
        {"scale": -0.5, "zero_point": 1},
        {"scale": 1, "zero_point": -129},
        {"scale": 1, "zero_point": 128},
        {"scale": 1, "zero_point": 1.3},
        {"scale": [0.1], "zero_point": 0},
        {"scale": 1},
        {"zero_point": 1},
        {"scale": True, "zero_point": 0},
    ],
)
@pytest.mark.parametrize("site", ["policy", "r", "c"])
def test_invalid_quantization_is_rejected(tmp_path, q, site):
    p = fixture(tmp_path, "|i1", quantization={"scale": 1.0, "zero_point": 0})
    obj = p.policy["model_input"] if site == "policy" else p.item(site)["stages"]["model_input"]
    obj["quantization"] = q
    p.prepare()
    invoke(
        2,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "rejected",
        cwd=tmp_path,
    )
    assert not (tmp_path / "rejected").exists()


@pytest.mark.parametrize(
    "fault,code,status",
    [
        (None, 0, "MATCH"),
        ("scale", 1, "MISMATCH"),
        ("zero", 1, "MISMATCH"),
        ("missing", 2, "MISSING"),
        ("raw", 1, "MATCH"),
    ],
)
def test_integer_codes_dominate_dequantized_closeness(tmp_path, fault, code, status):
    q = {"scale": 1e-9, "zero_point": -128}
    p = fixture(tmp_path, "|i1", value=124, quantization=q)
    if fault == "raw":
        p.put("c", "model_input", p.tensor(125).astype("|i1"))
        p.item("c")["stages"]["model_input"]["quantization"] = q
    if fault == "scale":
        p.item("c")["stages"]["model_input"]["quantization"] = dict(q, scale=2e-9)
    if fault == "zero":
        p.item("c")["stages"]["model_input"]["quantization"] = dict(q, zero_point=127)
    if fault == "missing":
        del p.item("c")["stages"]["model_input"]["quantization"]
    row = audit(p, code)
    assert row["metrics"]["different_pixels"] == (20 if fault == "raw" else 0)
    trial = row["quantization"]
    assert trial["diagnostic_only"] is True
    assert trial["expected"] == trial["ref"] == q
    assert trial["ref_status"] == "MATCH" and trial["cand_status"] == status
    assert trial["dequantized_max_abs"] == ({"raw": 1e-9, None: 0}.get(fault))
    if code == 2:
        assert row["status"] == "INCOMPLETE"
    p.prepare()
    pre = invoke(
        2 if status != "MATCH" else 0,
        "preflight",
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        cwd=tmp_path,
    )
    assert b"preflight" in pre.stdout or b"compare" in pre.stdout


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_integer_exact_even_if_floating_tolerances_present(tmp_path, dtype):
    a = np.zeros((4, 5, 3), dtype=dtype)
    np.save(tmp_path / "a", a)
    a[0, 0, 0] = 1
    np.save(tmp_path / "b", a)
    expected = int(dtype == "|i1")
    doc = diff_html(tmp_path, expected, "a.npy", "b.npy", "--atol", "1", "--rtol", "1")
    assert doc["result"]["metrics"]["different_elements"] == expected


def test_two_wrong_dtypes_use_actual_physical_limit(tmp_path):
    p = fixture(tmp_path, "<f2")
    p.policy["model_input"]["value_range"] = [-1e8, 1e8]
    p.policy["rtol"] = 1
    p.put("r", "model_input", p.tensor(1e6))
    p.put("c", "model_input", p.tensor(1.5e6))
    row = audit(p, 1)
    assert row["codes"] == ["ABI"]
    assert row["observed_dtypes"] == ["<f4", "<f4"]
    assert row["metrics"]["different_elements"] == 0


@pytest.mark.parametrize("where", ["policy", "c", "r"])
def test_unexpected_quantization_is_never_implicit(tmp_path, where):
    q = {"scale": 0.125, "zero_point": -4}
    p = fixture(tmp_path, "|i1")
    if where == "policy":
        p.policy["model_input"]["quantization"] = q
        stage = audit(p, 2)
        assert stage["ref_codes"] == stage["cand_codes"] == ["MISSING"]
    else:
        p.item(where)["stages"]["model_input"]["quantization"] = q
        stage = audit(p, 1)
        assert (
            stage["quantization"]["ref_status" if where == "r" else "cand_status"] == "UNEXPECTED"
        )
        assert stage["codes"] == ["ABI"]
    assert stage["quantization"]["dequantized_max_abs"] is None


@pytest.mark.parametrize("bad", ["atol", "rtol", "fractional", "under", "over"])
def test_integer_input_policy_requires_exact_codes(tmp_path, bad):
    p = fixture(tmp_path, "|i1")
    if bad in ("atol", "rtol"):
        p.policy[bad] = 1e-6
    else:
        p.policy["model_input"]["value_range"] = {
            "fractional": [-127.5, 127],
            "under": [-129, 127],
            "over": [-128, 128],
        }[bad]
    p.prepare()
    invoke(
        2,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "rejected",
        cwd=tmp_path,
    )
    assert not (tmp_path / "rejected").exists()


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_cross_layout_remains_physical_mismatch(tmp_path, dtype):
    p = fixture(tmp_path, dtype)
    other = p.tensor(0).astype(dtype).transpose(0, 2, 3, 1).copy()
    p.put("c", "model_input", other, layout="NHWC")
    d = audit(p, 1)
    assert d["metrics"] is None and "ABI" in d["codes"]
    trials = load(p.out / "explain.json")["cases"][0]
    assert "layout_trial" not in trials and trials["fp16"]["reason"] == "INCOMPATIBLE"


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
@pytest.mark.parametrize("stage", ["decoded", "resized", "letterbox", "model_input"])
def test_new_types_do_not_change_legacy_contracts(tmp_path, dtype, stage):
    p = Pair(tmp_path)
    x = p.tensor() if stage == "model_input" else p.image()
    p.put("c", stage, x.astype(dtype))
    audit(p, 1)
    row = load(p.out / "report.json")["cases"][0]["stages"][stage]
    assert row["metrics"] is None and row["cand_codes"] == ["ABI"]


@pytest.mark.parametrize("fault", ["file", "hash", "origin", "missing", "quantization"])
def test_failure_does_not_license_numeric_claims(tmp_path, fault):
    p = fixture(tmp_path, "|i1", quantization={"scale": 1.0, "zero_point": -2})
    m = p.item("c")["stages"]["model_input"]
    if fault == "file":
        (p.root / "c" / m["file"]).unlink()
    elif fault == "hash":
        m["sha256"] = "1" * 64
    elif fault == "origin":
        p.item("c")["source_sha256"] = "2" * 64
    elif fault == "missing":
        del p.item("c")["stages"]["model_input"]
    else:
        del m["quantization"]
    d = audit(p, 2)
    assert d["status"] == "INCOMPLETE"
    assert (d["metrics"] is not None) == (fault == "quantization")
    assert d["quantization"]["dequantized_max_abs"] is None
