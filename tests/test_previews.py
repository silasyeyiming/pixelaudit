"""Decode the offline representation without invoking product code."""

import json

import numpy as np
import pytest
from test_protocol import Pair, invoke

from integration.public.preview import unpack


def view(path):
    return json.loads(
        path.read_text().split('id="payload" type="application/json">')[1].split("</script>")[0]
    )[0]["preview"]


@pytest.mark.parametrize("layout", ["hwc", "nhwc", "nchw"])
@pytest.mark.parametrize("kind", ["palette", "unmapped", "integer"])
def test_lossless_offline_arrays(tmp_path, kind, layout):
    rng = np.random.default_rng(58)
    values = rng.integers(0, 255, (2, 35, 53, 3), dtype=np.uint8)
    if kind == "palette":
        values = values.astype("<f4") / 255
        values[0, 0, 0, 0] = -0.0
    if kind == "unmapped":
        values = rng.standard_normal(values.shape).astype("<f4")
    arrays = {
        "hwc": values,
        "nhwc": values[:, None],
        "nchw": values.transpose(0, 3, 1, 2)[:, None],
    }[layout]
    for i, a in enumerate(arrays):
        np.save(tmp_path / f"{i}", np.ascontiguousarray(a))
    invoke(
        1,
        "diff",
        "0.npy",
        "1.npy",
        "--layout",
        layout,
        "--preview",
        "local",
        "-o",
        "d.html",
        cwd=tmp_path,
    )
    payload = view(tmp_path / "d.html")
    pixels = payload["items"]["array/model_input"]["pixels"]
    assert (
        pixels.get("encoding")
        == {"palette": "indexed32", "unmapped": None, "integer": "delta8"}[kind]
    )
    assert unpack(pixels) == arrays.tobytes()
    assert payload["used"] <= payload["budget"]


def test_focus_privacy_and_budget(tmp_path):
    p = Pair(tmp_path, ("a", "z"), size=(280, 280))
    rng = np.random.default_rng(99)
    for side in ("c", "r"):
        p.put(side, "model_input", rng.random(p.tensor().shape, dtype=np.float32))
    p.prepare()
    args = [
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
    ]
    invoke(1, *args, "-o", "plain", cwd=tmp_path)
    for item in view(tmp_path / "plain/index.html")["items"].values():
        assert "pixels" not in item and "points" not in item
    for n in ("0", "49"):
        invoke(2, *args, "--preview", "local", "--preview-budget-mib", n, "-o", "bad", cwd=tmp_path)
    invoke(2, *args, "--preview", "none", "--preview-budget-mib", 1, "-o", "bad", cwd=tmp_path)
    invoke(
        1,
        *args,
        "--preview",
        "local",
        "--preview-budget-mib",
        1,
        "--preview-case",
        "z",
        "-o",
        "local",
        cwd=tmp_path,
    )
    data = view(tmp_path / "local/index.html")
    assert data["used"] <= data["budget"] == 1048576
    z = data["items"]["z/model_input"]
    assert "pixels" not in z
    for point in z["points"]:
        x, y, _ = point["at"]
        for side, tag in [("r", "reference"), ("c", "candidate")]:
            a = np.load(tmp_path / side / p.item(side)["stages"]["model_input"]["file"])
            assert point[tag] == a[0, :, y, x].tolist()
    assert z["points"]
    assert all(
        "pixels" not in v and "points" not in v
        for k, v in data["items"].items()
        if k.startswith("a/")
    )
    for f in ("report.json", "analysis.json"):
        assert (tmp_path / "plain" / f).read_bytes() == (tmp_path / "local" / f).read_bytes()


def test_budget_prioritizes_last_anomaly_over_first_pass(tmp_path):
    p = Pair(tmp_path, ("a", "z"), size=(152, 152))
    a = np.random.default_rng(711).random(p.tensor().shape, dtype=np.float32)
    b = a.copy()
    b[0, 2, 8, 10] = 0
    p.put("r", "model_input", a)
    p.put("c", "model_input", a)
    p.put("c", "model_input", b, 1)
    p.prepare()
    invoke(
        1,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "--preview",
        "local",
        "--preview-budget-mib",
        1,
        "-o",
        "view",
        cwd=tmp_path,
    )
    payload = view(tmp_path / "view/index.html")
    assert payload["used"] <= payload["budget"]
    assert "pixels" not in payload["items"].get("a/model_input", {})
    assert unpack(payload["items"]["z/model_input"]["pixels"]) == a.tobytes() + b.tobytes()


def test_point_only_keeps_distinct_channels_at_the_same_xy(tmp_path):
    # Different roles can share a pixel without sharing a channel. The
    # largest residual passes its relative tolerance, the other two fail.
    a = np.random.default_rng(198).random((1, 3, 256, 256), dtype=np.float32)
    a[0, :, 9, 13] = [0, 0, 64]
    b = a.copy()
    b[0, :, 9, 13] = [0.125, 0.25, 65]
    np.save(tmp_path / "a.npy", a)
    np.save(tmp_path / "b.npy", b)
    invoke(
        1,
        "diff",
        "a.npy",
        "b.npy",
        "--rtol",
        0.02,
        "--preview",
        "local",
        "--preview-budget-mib",
        1,
        "-o",
        "key.html",
        cwd=tmp_path,
    )
    item = view(tmp_path / "key.html")["items"]["array/model_input"]
    assert "pixels" not in item
    assert item["first"] == [13, 9, 0]
    assert item["spatial"]["regions"][0]["max_at_xyc"] == [13, 9, 1]
    assert [p["at"] for p in item["points"]] == [[13, 9, 0], [13, 9, 2], [13, 9, 1]]
