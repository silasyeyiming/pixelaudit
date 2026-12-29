"""Alpha 2 regressions exercise the CLI with manifests built outside the product."""

import numpy as np
import pytest
from PIL import Image
from test_protocol import Pair, invoke, load, write


@pytest.mark.parametrize("side", ("r", "c"))
@pytest.mark.parametrize("layout", ("HWC", "NHWC", "NCHW"))
def test_optional_snapshot_not_compared_with_absent_peer(tmp_path, side, layout):
    pair = Pair(tmp_path, size=(7, 5))
    other = "r" if side == "c" else "c"
    del pair.item(other)["stages"]["resized"]
    x = pair.image(42)
    array = {"HWC": x, "NHWC": x[None], "NCHW": x.transpose(2, 0, 1)[None]}[layout]
    pair.put(side, "resized", array, layout=layout)
    pair.put("c", "model_input", pair.tensor(0.2))
    result = pair.check(1)[0]
    assert result["stages"]["resized"]["status"] == "SKIP"
    previous = pair.out / "report.json"
    pair.runs["c"]["run_id"] = "new"
    pair.put("c", "model_input", pair.tensor())
    pair.check(0, old=previous)
    assert pair.changes["cases"][0]["change"] == "resolved"
    # A pair of snapshots now provides a different coverage level.
    pair.put(other, "resized", x)
    assert b"BASELINE_CHANGED" in pair.check(2, old=previous, invalid=True)


def test_optional_nhwc_does_not_hide_corrupt_geometry(tmp_path):
    pair = Pair(tmp_path, size=(7, 5))
    del pair.item("r")["stages"]["resized"]
    pair.put("c", "resized", pair.image()[None], layout="NHWC")
    pair.check(0)
    previous = pair.out / "report.json"
    data = load(previous)
    data["cases"][0]["stages"]["resized"]["cand_shape"] = [1, 6, 7, 3]
    write(previous, data)
    pair.runs["c"]["run_id"] = "new"
    assert b"BASELINE_CHANGED" in pair.check(2, old=previous, invalid=True)


@pytest.mark.parametrize(
    ("count", "edge", "input_only", "rc"),
    [
        (1, 8192, False, 2),
        (1, 8192, True, 2),
        (68, 4096, False, 0),
        (69, 4096, False, 2),
        (69, 4096, True, 0),
        (85, 4096, True, 0),
        (86, 4096, True, 2),
        (2, 640, False, 0),
    ],
)
def test_preflight_includes_header_and_per_side_limits(tmp_path, count, edge, input_only, rc):
    images = tmp_path / "images"
    images.mkdir()
    img = Image.fromarray(np.zeros((2, 3, 3), np.uint8))
    for i in range(count):
        img.save(images / f"{i}.png")
    out = tmp_path / "spec"
    args = ["init", "--images", images, "--out", out, "--width", edge, "--height", edge]
    if input_only:
        args.append("--input-only")
    run = invoke(rc, *args)
    if rc:
        assert b"LIMIT" in run.stderr and not out.exists()
        assert not list(tmp_path.glob(".pixelaudit-*"))
    else:
        data = load(out / "capacity.json")
        assert data["input_per_side"] == count * (edge * edge * 12 + 128)
        assert data["full_required_per_side"] == count * (edge * edge * 15 + 18 + 3 * 128)
        assert (out / "full.json").exists() is not input_only
