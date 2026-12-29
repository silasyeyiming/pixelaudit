"""Reject impossible trial facts even after the local index digest is refreshed."""

import json

import numpy as np
import pytest
from test_protocol import Pair, invoke, load, write

from integration.public.assertions import batch_args


def export(pair, code):
    pair.prepare()
    folder = pair.root / "out"
    invoke(code, "compare", *batch_args(pair.root), "--explain", "--no-html", "-o", folder)
    direct = json.loads(invoke(code, "inspect", folder, "--agent", "--all").stdout)
    assert direct["read_status"] == "OK" and direct["source_exit_code"] == code
    return folder, load(folder / "explain.json"), load(folder / "review.json")


def reject(folder, trial, index):
    index["explain_sha256"] = write(folder / "explain.json", trial)
    write(folder / "review.json", index)
    # No separately trusted digest. The contradiction is in the material itself.
    result = json.loads(invoke(2, "inspect", folder, "--agent", "--all").stdout)
    assert result["read_status"] == "ERROR" and result["error"]["code"] == "EXPLAIN_MISMATCH"
    assert result["status"] is result["source_exit_code"] is None
    assert "cases" not in result and "ticket" not in result


@pytest.mark.parametrize("delta", [0, 34])
def test_constant_fill_must_match_measured_region(tmp_path, delta):
    p = Pair(tmp_path)
    for side in ("r", "c"):
        p.item(side)["geometry"].update(resized_wh=[5, 3], pad_ltrb=[0, 1, 0, 0])
        p.put(side, "resized", p.image()[1:])
        image = p.image()
        image[0, :, 0] = 91 + (delta if side == "c" else 0)
        p.put(side, "letterbox", image)
    folder, trial, index = export(p, int(delta > 0))
    padding = trial["cases"][0]["padding"]
    top = padding["regions"]["top"]
    assert padding["status"] == ("FILL_ONLY" if delta else "UNCHANGED")
    assert top["max_abs"] == delta and top["different_pixels"] == (5 if delta else 0)
    # The whole-border and per-edge values agree with each other, but no longer
    # with the measured zero difference or the recorded absolute peak.
    for item in (padding, top):
        item["cand_fill_bgr"][0] += 1
    reject(folder, trial, index)


@pytest.mark.parametrize("variant", ["converted_count", "single_coordinate"])
def test_fp16_counts_and_unique_residual_must_be_possible(tmp_path, variant):
    p = Pair(tmp_path)
    ref = p.tensor(0.1)
    cand = ref.astype(np.float16).astype(np.float32)
    if variant == "single_coordinate":
        cand[0, 0, 0, 0] = 0.25
    p.put("r", "model_input", ref)
    p.put("c", "model_input", cand)
    folder, trial, index = export(p, 1)
    fp = trial["cases"][0]["fp16"]
    assert fp["original_different_elements"] == fp["converted_elements"] == ref.size
    if variant == "converted_count":
        assert fp["status"] == "EXACT" and fp["unequal_elements"] == 0
        fp["converted_elements"] = 1
    else:
        assert fp["different_elements"] == fp["unequal_elements"] == 1
        assert fp["first_at_xyc"] == fp["first_unequal_at_xyc"] == fp["max_at_xyc"] == [0, 0, 0]
        fp["max_at_xyc"] = [1, 0, 0]
    index["cases"][0]["explain"]["fp16"] = fp
    reject(folder, trial, index)
