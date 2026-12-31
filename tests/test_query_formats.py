"""Check formal, diagnostic and unverified outcomes separately."""

import json
import numpy as np
import pytest
from test_machine_query import query
from test_production_types import fixture
from test_protocol import Pair, invoke, load

FILES = ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]


def read(root, code, *extra):
    d = query(code, "compare", *FILES, *extra, "-o", "new", cwd=root)
    packet = query(
        code, "inspect", "new", "--sample", "1", "--expect", d["review_sha256"], cwd=root
    )
    assert d["status"] == packet["status"]
    assert d["policy"] == packet["policy"]
    return packet["focus"]["items"][0]


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
@pytest.mark.parametrize("value", [-6, -3, 1])
def test_matching_codes_can_fail_both_ranges(tmp_path, dtype, value):
    p = fixture(tmp_path, dtype, value=value)
    p.policy["model_input"]["value_range"] = [-3, 3]
    p.prepare()
    ok = abs(value) <= 3
    row = read(tmp_path, 0 if ok else 1)
    s = row["current"]["stages"]["model_input"]
    assert s["observed_dtypes"] == [dtype, dtype]
    for side in ["ref", "cand"]:
        assert s["rules"][side]["range"] == ("COMPLIANT" if ok else "CONFLICT")
    assert s["numeric"]["relation"] == "EQUAL" and s["numeric"]["over_tolerance_pixels"] == 0


@pytest.mark.parametrize(
    "change,code,expect",
    [
        ("ok", 0, "MATCH"),
        ("missing", 2, "MISSING"),
        ("offset", 1, "MISMATCH"),
        ("different", 1, "MATCH"),
    ],
)
def test_per_tensor_metadata_does_not_change_the_raw_code_measurement(
    tmp_path, change, code, expect
):
    quant = dict(scale=0.03125, zero_point=-11)
    p = fixture(tmp_path, "|i1", value=-128, quantization=quant)
    if change == "different":
        p.put("c", "model_input", p.tensor(127).astype("i1"))
        p.item("c")["stages"]["model_input"]["quantization"] = quant
    if change == "missing":
        del p.item("c")["stages"]["model_input"]["quantization"]
    if change == "offset":
        p.item("c")["stages"]["model_input"]["quantization"] = dict(quant, zero_point=0)
    p.prepare()
    row = read(tmp_path, code)
    s = row["current"]["stages"]["model_input"]
    q = s["quantization"]
    assert (
        q == load(tmp_path / "new/report.json")["cases"][0]["stages"]["model_input"]["quantization"]
    )
    assert s["rules"]["expected"]["quantization"] == quant
    assert q["diagnostic_only"] and q["cand_status"] == expect and q["ref_status"] == "MATCH"
    assert (
        s["rules"]["cand"]["status"]
        == {"MISSING": "UNKNOWN", "MATCH": "COMPLIANT", "MISMATCH": "CONFLICT"}[expect]
    )
    assert s["rules"]["ref"]["range"] == "COMPLIANT" and s["rules"]["cand"]["range"] == "COMPLIANT"
    assert s["numeric"]["max_abs"] == (255 if change == "different" else 0)
    if expect == "MATCH":
        assert q["dequantized_max_abs"] == s["numeric"]["max_abs"] * quant["scale"]
    else:
        assert q["dequantized_max_abs"] is None
    if expect == "MISMATCH":
        assert "quantization" in json.dumps(row["issues"])


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_new_quick_types_are_never_mislabelled_as_an_old_contract(tmp_path, dtype):
    vals = np.array([-12, 0, 11], dtype=dtype)
    a = tmp_path / "values.npy"
    np.save(a, np.tile(vals, (4, 6, 1)))
    for mode in ["--answer=3", "--json", "--agent"]:
        err = invoke(2, "diff", a, a, mode)
        assert b"--json=2" in err.stdout + err.stderr
    d = query(0, "diff", a, a)
    assert d["ref"]["dtype"] == d["cand"]["dtype"] == dtype
    assert d["numeric"]["relation"] == "EQUAL"


def test_jpeg_archive_reports_what_was_verified(tmp_path):
    from test_production_jpeg import batch, jpeg

    p = Pair(tmp_path, size=(17, 11))
    batch(p, jpeg(True, 8))
    entry = read(tmp_path, 0, "--originals", "originals")["current"]
    assert entry["jpeg"] == p.suite["cases"][0]["jpeg"]
    assert entry["jpeg"]["exif_orientation"] == 8 and entry["jpeg"]["coding"] == "progressive"
    assert entry["stages"]["decoded"]["numeric"]["relation"] == "EQUAL"
