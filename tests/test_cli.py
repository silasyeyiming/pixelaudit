import json

import numpy as np
import pytest
from PIL import Image
from test_protocol import GOLD, invoke, sha, validate


def save(p, x):
    np.save(p, x, allow_pickle=False)
    return p


@pytest.mark.parametrize("layout", ["hwc", "nhwc", "nchw"])
@pytest.mark.parametrize("kind", ["u1", "<f4"])
def test_random_numeric_oracle(tmp_path, layout, kind):
    rng = np.random.default_rng(17401)
    for w, h in [(1, 1), (4, 3), (31, 24), (13, 27), (10, 51)]:
        x = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        y = x.copy()
        y[::2, ::3, ::2] = 255 - y[::2, ::3, ::2]
        if kind != "u1":
            x = x.astype("<f4") / 255
            y = y.astype("<f4") / 255

        def packed(z):
            if layout == "hwc":
                return z
            return z[None] if layout == "nhwc" else z.transpose(2, 0, 1)[None]

        a = save(tmp_path / "a.npy", packed(x))
        b = save(tmp_path / "b.npy", packed(y))
        delta = np.abs(x.astype("f8") - y.astype("f8"))
        fail = delta > (0 if kind == "u1" else 0.05 + 0.1 * np.abs(x.astype("f8")))
        p = invoke(
            int(fail.any()),
            "diff",
            a,
            b,
            "--layout",
            layout,
            "--atol",
            ".05",
            "--rtol",
            ".1",
            "--json",
        )
        q = json.loads(p.stdout)
        m = q["result"]["metrics"]
        assert q["format"] == "pixelaudit.diff/1"
        assert not any(key in q for key in ("policy", "suite_sha256", "ref_id"))
        assert m["different_elements"] == fail.sum()
        assert m["different_pixels"] == fail.any(axis=-1).sum()
        assert abs(m["mean_abs"] - delta.mean()) < 1e-12
        assert m["max_abs"] == delta.max()

        def first(mask):
            if not mask.any():
                return None
            row, col, c = np.argwhere(mask)[0]
            return [col, row, c]

        assert m["max_at_xyc"] == first(delta == delta.max())
        assert q["first_at_xyc"] == first(fail)


@pytest.mark.parametrize(
    "reason",
    [
        "fp16_big",
        "bool",
        "gray",
        "alpha",
        "batch",
        "fortran",
        "big",
        "v2",
        "ambiguous",
        "trailing",
        "overflow",
        "empty",
        "signed16",
        "shapezero",
        "padded",
    ],
)
def test_diff_rejects_unknowns(tmp_path, reason):
    x = np.ones((4, 6, 3), dtype=np.uint8)
    values = {
        "fp16_big": x.astype(">f2"),
        "bool": x.astype(bool),
        "gray": x[:, :, 0],
        "alpha": np.zeros((4, 6, 4), np.uint8),
        "batch": np.stack((x, x)),
        "fortran": np.asfortranarray(x),
        "big": x.astype(">f4"),
        "ambiguous": np.zeros((1, 3, 4, 3), np.uint8),
        "empty": x[:0],
        "signed16": x.astype("<i2"),
    }
    p = save(tmp_path / "raw.npy", values.get(reason, x))
    if reason == "trailing":
        p.write_bytes(p.read_bytes() + b"!")
    if reason == "overflow":
        p.write_bytes(
            p.read_bytes()
            .replace(b"4, 6", b"999999999999999999999999, 6")
            .replace(b" " * 24 + b"\n", b" \n")
        )
    if reason == "shapezero":
        p.write_bytes(p.read_bytes().replace(b"4, 6", b"0, 6"))
    if reason == "padded":
        p.write_bytes(p.read_bytes().replace(b"4, 6", b"04,6"))
    if reason == "v2":
        with p.open("wb") as f:
            np.lib.format.write_array(f, x, version=(2, 0))
    out = tmp_path / "bad.html"
    invoke(2, "diff", p, p, "-o", out)
    assert not out.exists()
    if reason == "ambiguous":
        invoke(0, "diff", p, p, "--layout", "nchw")


def test_diff_never_transforms_or_reuses(tmp_path):
    a = save(tmp_path / "tensorA.npy", np.ones((1, 3, 8, 9), dtype="<f4"))
    b = save(tmp_path / "tensorB.npy", np.ones((1, 8, 9, 3), dtype="<f4"))
    out = tmp_path / "report.html"
    p = invoke(1, "diff", a, b, "--json", "-o", out)
    q = json.loads(p.stdout)
    assert q["result"]["codes"] == ["SHAPE", "ABI"] and q["result"]["metrics"] is None
    assert str(tmp_path) not in out.read_text()
    old = sha(out.read_bytes())
    invoke(2, "diff", a, a, "-o", out)
    assert sha(out.read_bytes()) == old
    invoke(2, "diff", a, a, "--atol", "NaN")
    invoke(2, "diff", a, a, "--rtol", "inf")


def test_diff_nonfinite_and_unknown_range(tmp_path):
    a = save(tmp_path / "a.npy", np.full((9, 6, 3), 255, dtype="<f4"))
    invoke(0, "diff", a, a)
    p = save(tmp_path / "b.npy", np.full((9, 6, 3), np.nan, dtype="<f4"))
    payload = json.loads(invoke(1, "diff", p, p, "--json").stdout)
    assert payload["result"]["codes"] == ["NONFINITE"] and payload["result"]["metrics"] is None


def test_demo_from_clean_directory(tmp_path):
    out = tmp_path / "demo"
    invoke(0, "demo", "--out", out, cwd=tmp_path)
    invoke(2, "demo", "--out", out, cwd=tmp_path)
    text = (out / "index.html").read_text()
    assert "https://" not in text and str(tmp_path) not in text
    views = json.loads(
        text.split('<script id="payload" type="application/json">')[1].split("</script>")[0]
    )
    assert len(views) == 5
    for view in views:
        r = json.loads(view["raw"])
        validate("report", r)
        assert r["scope"] == "synthetic" and not view["preview"]["local"]
        assert all("pixels" not in pos for pos in view["preview"]["items"].values())
        assert (
            view["raw"].encode()
            == (out / ("A-" + r["cand_id"] + "-" + r["mode"]) / "report.json").read_bytes()
        )
    for src in GOLD.rglob("*.npy"):
        assert src.read_bytes() == (out / "evidence" / src.relative_to(GOLD)).read_bytes()


def test_probe_adaptive(tmp_path):
    for route, rule in [
        ([360, 359], "trunc"),
        ([360, 360], "nearest_even"),
        ([361, 360], "half_up"),
        ([361, 361], "ceil"),
    ]:
        r = json.loads(invoke(0, "probe", "rounding", *route, "--json").stdout)
        assert r["compatible"] == [rule] and r["next_wh"] is None
    for route, dims in [([], [1280, 721]), ([360], [1280, 719]), ([361], [1600, 901])]:
        p = tmp_path / (str(dims) + ".png")
        r = json.loads(invoke(0, "probe", "rounding", *route, "--json", "-o", p).stdout)
        assert r["next_wh"] == dims
        im = Image.open(p)
        assert im.mode == "RGB" and im.size == tuple(dims)
        assert im.getpixel((1, 1)) != im.getpixel((1, dims[1] - 1))
    assert (
        json.loads(invoke(0, "probe", "rounding", "359", "--json").stdout)["state"] == "out_of_set"
    )
    invoke(2, "probe", "rounding", 360, 360, 360)


def test_probe_color_blind_holdout(tmp_path):
    chart = tmp_path / "cal.png"
    invoke(0, "probe", "color", "--out", chart)
    rgb = np.asarray(Image.open(chart)).astype("<f4")
    for order in ("RGB", "BGR", "RBG", "GBR", "GRB", "BRG"):
        a = rgb[:, :, [("RGB").index(c) for c in order]] * np.array(
            [0.002, 0.001, 0.003], dtype="<f4"
        ) + np.float32(-0.23)
        p = save(tmp_path / "x.npy", a.transpose(2, 0, 1)[None])
        data = json.loads(
            invoke(0, "probe", "color", "--input", p, "--reference", "RGB", "--json").stdout
        )
        assert data["compatible"] == [order] and data["reference_compatible"] == (order == "RGB")
        assert "status" not in data and "exit_code" not in data
    rgb[480:] = 0
    p = save(tmp_path / "holdout.npy", rgb)
    data = json.loads(invoke(0, "probe", "color", "--input", p, "--json").stdout)
    assert data["state"] == "out_of_set" and data["fits"][0]["train_max"] == 0
    p = save(tmp_path / "flat.npy", rgb * 0)
    data = json.loads(invoke(0, "probe", "color", "--input", p, "--json").stdout)
    assert data["state"] == "ambiguous" and len(data["compatible"]) == 6


@pytest.mark.parametrize("layout", ["hwc", "nchw", "nhwc"])
@pytest.mark.parametrize("kind", ["|u1", "<f4"])
def test_only_full_channel_matches_are_suggested(tmp_path, layout, kind):
    from itertools import permutations

    def arranged(x):
        if layout == "hwc":
            return x
        return x.transpose(2, 0, 1)[None] if layout == "nchw" else x[None]

    y = np.arange(90, dtype=kind).reshape(5, 6, 3)
    b = save(tmp_path / "candidate.npy", arranged(y))
    for order in permutations(range(3)):
        x = y[..., list(order)].copy()
        if kind == "<f4":
            x[1, 2, 2] += 0.125
        a = save(tmp_path / "reference.npy", arranged(x))
        identity = order == (0, 1, 2)
        result = invoke(int(not identity), "diff", a, b, "--atol", 0.125, "--json")
        q = json.loads(result.stdout)
        expected = [] if identity else [list(order)]
        assert q.get("compatible_candidate_orders", []) == expected
        assert q["exit_code"] == int(not identity)
        assert q["result"]["metrics"]["different_pixels"] == (0 if identity else 30)
        assert q["result"]["codes"] == ([] if identity else ["VALUE"])
        x[-1, -1] = 0
        save(a, arranged(x))
        changed = json.loads(invoke(1, "diff", a, b, "--atol", 0.125, "--json").stdout)
        assert "compatible_candidate_orders" not in changed


def test_ambiguous_channel_orders_never_pass(tmp_path):
    a = save(tmp_path / "reference.npy", np.array([[[4, 4, 2]]], dtype="u1"))
    b = save(tmp_path / "candidate.npy", np.array([[[2, 4, 4]]], dtype="u1"))
    q = json.loads(invoke(1, "diff", a, b, "--atol", 99, "--json").stdout)
    assert q["compatible_candidate_orders"] == [[1, 2, 0], [2, 1, 0]]
    assert q["result"]["metrics"]["different_elements"] == 2
    assert q["status"] == "DIFF"
