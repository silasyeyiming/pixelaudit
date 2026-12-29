"""Use dense NumPy reductions and a separate pixel flood fill as the oracle."""

import json

import numpy as np
import pytest
from test_protocol import Pair, invoke, load, sha


def expected_regions(delta, over):
    active = set(zip(*np.nonzero(over.any(axis=2)), strict=True))
    regions = []
    while active:
        todo = [active.pop()]
        pixels = []
        while todo:
            y, x = todo.pop()
            pixels.append((y, x))
            for yy in range(y - 1, y + 2):
                for xx in range(x - 1, x + 2):
                    if (yy, xx) in active:
                        active.remove((yy, xx))
                        todo.append((yy, xx))
        ys, xs = zip(*pixels, strict=True)
        values = [(-delta[y, x, c], y, x, c) for y, x in pixels for c in range(3) if over[y, x, c]]
        neg, y, x, c = min(values)
        regions.append(
            dict(
                bbox_xyxy=[min(xs), min(ys), max(xs) + 1, max(ys) + 1],
                different_pixels=len(pixels),
                different_elements=len(values),
                max_abs=-neg,
                max_at_xyc=[x, y, c],
            )
        )

    def order(r):
        x, y, c = r["max_at_xyc"]
        return -r["max_abs"], -r["different_pixels"], y, x, c

    return sorted(regions, key=order)


def verify(a, b, atol, rtol, stats):
    delta = np.abs(a.astype(float) - b.astype(float))
    over = delta > atol + rtol * np.abs(a.astype(float))
    np.testing.assert_allclose(stats["row_mae"], delta.mean(axis=(1, 2)), rtol=1e-13)
    np.testing.assert_allclose(stats["column_mae"], delta.mean(axis=(0, 2)), rtol=1e-13)
    assert stats["p999_abs"] == np.quantile(delta, 0.999, method="inverted_cdf")
    regions = expected_regions(delta, over)
    assert stats["region_count"] == len(regions)
    assert stats["regions"] == regions[:8]


def diff(tmp_path, a, b, layout, atol=0, rtol=0, code=1):
    for name, x in [("a", a), ("b", b)]:
        buf = {"hwc": x, "nhwc": x[None], "nchw": x.transpose(2, 0, 1)[None]}[layout]
        np.save(tmp_path / name, np.ascontiguousarray(buf))
    run = invoke(
        code,
        "diff",
        "a.npy",
        "b.npy",
        "--json",
        "--layout",
        layout,
        "--atol",
        atol,
        "--rtol",
        rtol,
        cwd=tmp_path,
    )
    return json.loads(run.stdout)["analysis"]


@pytest.mark.parametrize("layout", ["nchw", "nhwc", "hwc"])
@pytest.mark.parametrize("dtype", [np.float32, np.uint8])
@pytest.mark.parametrize("density", [0.07, 0.32, 1.0])
def test_random_spatial_oracle(tmp_path, layout, dtype, density):
    rng = np.random.default_rng(83)
    a = rng.integers(0, 256, (47, 70, 3), dtype=np.uint8).astype(dtype)
    b = np.where(
        rng.random(a.shape[:2])[:, :, None] < density, rng.integers(0, 256, a.shape), a
    ).astype(dtype)
    if dtype == np.float32:
        a /= 255
        b /= 255
    # Integer arrays always compare exactly, even with non-zero CLI tolerances.
    s = diff(tmp_path, a, b, layout, 0.25, 0.08)
    verify(a, b, *((0, 0) if dtype == np.uint8 else (0.25, 0.08)), s)


def test_diagonals_late_merge_holes_and_ties(tmp_path):
    a = np.zeros((7, 11, 3), np.float32)
    b = a.copy()
    b[0, :7:2, 2] = 1
    b[1, 1:7:2, 0] = 1
    b[2:5, [0, 6], 1] = 0.5
    b[4, 1:6, :] = 0.25
    b[-1, -1] = 1
    s = diff(tmp_path, a, b, "hwc")
    verify(a, b, 0, 0, s)
    assert s["region_count"] == 2
    assert s["regions"][0]["max_at_xyc"] == [0, 0, 2]


@pytest.mark.parametrize("n", [1, 3, 4, 15])
def test_p999_exact_nearest_rank(tmp_path, n):
    a = np.zeros((25, 40, 3), np.float32)
    b = a.copy()
    b.flat[:n] = np.arange(1, n + 1)
    s = diff(tmp_path, a, b, "hwc")
    assert s["p999_abs"] == max(0, n - 3)
    assert s["region_count"] == 1
    verify(a, b, 0, 0, s)


def test_peaks_only_include_failing_channels(tmp_path):
    a = np.zeros((2, 2, 3), np.float32)
    a[1, 1, 1] = 64
    b = a.copy()
    b[1, 1] = [1, 68, 0.25]
    s = diff(tmp_path, a, b, "nhwc", 0.25, 0.1)
    assert s["regions"][0]["max_at_xyc"] == [1, 1, 0] and s["p999_abs"] == 4
    verify(a, b, 0.25, 0.1, s)


def test_under_tolerance_keeps_magnitude(tmp_path):
    a = np.zeros((5, 8, 3), np.float32)
    b = a.copy()
    b[:, 0] = 0.25
    s = diff(tmp_path, a, b, "hwc", 0.25, code=0)
    assert s["column_mae"][0] == 0.25 and s["region_count"] == 0
    verify(a, b, 0.25, 0, s)
    b[2, 3, 0] = np.inf
    assert diff(tmp_path, a, b, "hwc") is None
    assert diff(tmp_path, a, a[:2], "hwc") is None


def test_missing_and_known_differences_can_overlap(tmp_path):
    p = Pair(tmp_path, tuple(f"s-{i}" for i in range(13)))
    for case in p.runs["c"]["cases"]:
        del case["stages"]["decoded"]
    for i in range(6):
        p.put("c", "model_input", p.tensor(0.5), index=i)
    cases = p.check(2)
    assert all(c["status"] == "INCOMPLETE" for c in cases)
    index = load(p.out / "analysis.json")
    assert index["summary"] == dict(
        total=13, incomplete=13, confirmed_diff=6, input_diff=6, passed=0, incomplete_with_diff=6
    )
    assert index["report_sha256"] == sha((p.out / "report.json").read_bytes())
    assert all("decoded" not in case for case in index["cases"].values())
    assert index["cases"]["s-2"]["model_input"]["region_count"] == 1
    assert index["cases"]["s-9"]["model_input"]["row_mae"] == [0] * 4
    assert not (p.out / "index.html").exists()


def test_big_indexes_spill_to_hashed_profiles(tmp_path):
    p = Pair(tmp_path, tuple(f"s-{i}" for i in range(34)), size=(8192, 1))
    p.check(0)
    index = load(p.out / "analysis.json")
    assert (p.out / "analysis.json").stat().st_size < 8 * 1024**2
    shards = 0
    for case in index["cases"].values():
        for profile in case.values():
            if "file" in profile:
                shards += 1
                path = p.out / profile["file"]
                assert sha(path.read_bytes()) == profile["sha256"]
                profile = load(path)
            assert profile["column_mae"] == [0.0] * 8192
    assert shards > 0
