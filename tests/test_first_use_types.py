"""Display the original type, captures and policy metadata without changing the verdict."""

import base64
import json
import re
import zlib

import numpy as np
import pytest
from test_first_use import BATCH
from test_first_use_policy import page
from test_production_jpeg import batch, jpeg
from test_production_types import fixture
from test_protocol import Pair, invoke


@pytest.mark.parametrize("dtype, label", [("<f2", "float16"), ("|i1", "int8")])
def test_untouched_signed_values_survive_quick_html(tmp_path, dtype, label):
    left, right = np.zeros((2, 1, 3, 4, 5), dtype=dtype)
    if dtype == "<f2":
        left[0, 2, 1, 4] = -0.0
        right[0, 2, 1, 4] = 2.0**-24
    else:
        left[0, 2, 1, 4] = -128
        right[0, 2, 1, 4] = 127
    for name, array in [("left", left), ("right", right)]:
        np.save(tmp_path / name, array)
    proc = invoke(
        1, "diff", "left.npy", "right.npy", "--preview", "local", "-o", "raw.html", cwd=tmp_path
    )
    html = (tmp_path / "raw.html").read_text()
    assert label in re.search(r"<noscript>(.*?)</noscript>", html, re.S)[1]
    assert label in proc.stderr.decode()
    (view,) = json.loads(
        re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)[1]
    )
    (record,) = view["preview"]["items"].values()
    packed = record["pixels"]
    assert packed["dtype"] == dtype
    assert zlib.decompress(base64.b64decode(packed["data"])) == left.tobytes() + right.tobytes()


@pytest.mark.parametrize("status,code", [("MATCH", 1), ("MISSING", 2), ("MISMATCH", 1)])
def test_raw_codes_and_quantization_are_independent(tmp_path, status, code):
    q = {"scale": 1 / 32, "zero_point": -3}
    p = fixture(tmp_path, "|i1", value=-128, quantization=q)
    if status == "MATCH":
        p.put("c", "model_input", p.tensor(127).astype("|i1"))
        p.item()["stages"]["model_input"]["quantization"] = q
    elif status == "MISSING":
        del p.item()["stages"]["model_input"]["quantization"]
    else:
        p.item()["stages"]["model_input"]["quantization"] = dict(q, zero_point=1)
    p.prepare()
    result = invoke(code, *BATCH, "--lang", "en", "-o", "audit", cwd=tmp_path)
    static, view = page(tmp_path)
    for text in [result.stderr.decode(), static]:
        assert f"Candidate {status}" in text and "zero_point -3" in text
        if status == "MATCH":
            assert "Max absolute error 255" in text
            assert "Dequantized max error (diagnostic only) 7.96875" in text
        else:
            assert "Exactly equal" in text and "Dequantization unavailable" in text
    stage = json.loads(view["raw"])["cases"][0]["stages"]["model_input"]
    assert stage["quantization"]["cand_status"] == status


@pytest.mark.parametrize("tag,code", [(6, 0), (3, 2)])
def test_observed_jpeg_metadata_stays_distinct_from_declaration(tmp_path, tag, code):
    p = Pair(tmp_path, size=(17, 11))
    batch(p, jpeg(True, 6))
    p.suite["cases"][0]["jpeg"]["exif_orientation"] = tag
    p.prepare()
    result = invoke(
        code, *BATCH, "--originals", "originals", "--lang", "en", "-o", "audit", cwd=tmp_path
    )
    static, _ = page(tmp_path)
    for text in [result.stderr.decode(), static]:
        assert f"Suite JPEG progressive · 17×11 · EXIF {tag}" in text
        assert "Original JPEG progressive · 17×11 · EXIF 6" in text
        assert "ICC" in text and ("JPEG_MISMATCH" in text) == (code == 2)
