"""Adversarial consistency of the explanation, independent of its outer digest."""

import numpy as np
import pytest
from test_protocol import Pair
from test_v52_trial_binding import export, reject


def test_conversion_count_cannot_hide_a_large_peak(tmp_path):
    p = Pair(tmp_path)
    p.put("r", "model_input", p.tensor(0.1))
    p.put("c", "model_input", p.tensor(0.8))
    folder, trial, index = export(p, 1)
    fp = trial["cases"][0]["fp16"]
    assert (
        fp["max_abs"] > 0.69 and fp["converted_elements"] == fp["original_different_elements"] == 60
    )
    fp.update(
        status="EXACT",
        max_abs=0.0,
        unequal_elements=0,
        different_elements=0,
        max_at_xyc=None,
        first_at_xyc=None,
        first_unequal_at_xyc=None,
    )
    index["cases"][0]["explain"]["fp16"] = fp
    reject(folder, trial, index)


@pytest.mark.parametrize("kind", ["peak_first", "no_space"])
def test_nonuniform_border_observation_order(tmp_path, kind):
    p = Pair(tmp_path)
    for side in ("r", "c"):
        p.item(side)["geometry"].update(resized_wh=[5, 3], pad_ltrb=[0, 1, 0, 0])
        p.put(side, "resized", p.image()[1:])
        image = p.image()
        if side == "c":
            image[0] = np.array([1, 2, 3, 4, 5] if kind == "no_space" else [5, 4, 3, 2, 1])[:, None]
        p.put(side, "letterbox", image)
    folder, trial, index = export(p, 1)
    top = trial["cases"][0]["padding"]["regions"]["top"]
    assert top["cand_fill_bgr"] is None and top["different_elements"] == 15
    top["first_at_xyc"] = [1, 0, 0]
    index["cases"][0]["explain"]["padding"]["regions"]["top"]["first_at_xyc"] = top["first_at_xyc"]
    reject(folder, trial, index)


@pytest.mark.parametrize("kind", ["unequal", "over"])
def test_nonleading_first_observation_in_full_tensor(tmp_path, kind):
    p = Pair(tmp_path)
    p.put("r", "model_input", p.tensor(0.1))
    cand = p.tensor(0.4)
    cand[0, 2, 3, 4] = 0.9
    p.put("c", "model_input", cand)
    folder, trial, index = export(p, 1)
    fp = trial["cases"][0]["fp16"]
    assert fp["max_at_xyc"] == [4, 3, 2]
    fp["first_at_xyc"] = [1, 0, 0]
    if kind == "unequal":
        fp["first_unequal_at_xyc"] = [1, 0, 0]
    index["cases"][0]["explain"]["fp16"] = fp
    reject(folder, trial, index)


@pytest.mark.parametrize("x", [0.5 + 2**-12, 0.5 - 2**-13, 2**-25, 32.03001, 65000.0])
def test_actual_half_tie_and_range_controls(tmp_path, x):
    p = Pair(tmp_path)
    values = p.tensor(x)
    p.put("r", "model_input", values)
    p.put("c", "model_input", values.astype("f2").astype("<f4"))
    _, trial, _ = export(p, int(x > 1 or abs(x - float(np.float16(x))) > p.policy["atol"]))
    assert trial["cases"][0]["fp16"]["status"] == "EXACT"


@pytest.mark.parametrize("seed", range(10))
def test_scattered_byte_and_half_precision_controls(tmp_path, seed):
    # Varied geometric offsets, ties, relative tolerance and both sides of
    # the legal range. The validator must accept its own real observations.
    p = Pair(tmp_path, size=(13, 8))
    rng = np.random.default_rng(seed)
    ref = rng.random(p.tensor().shape, dtype=np.float32)
    if seed % 3 == 1:
        ref *= np.float32(-1.5)
    cand = ref.astype("f2").astype("<f4")
    cand[:, :, 1::3, 1::5] = np.float32(0.1)
    p.policy.update(rtol=[0.0, 1e-5, 0.6][seed % 3], atol=[0.0, 1e-4][seed % 2])
    for side, tensor in (("r", ref), ("c", cand)):
        p.put(side, "model_input", tensor)
        p.item(side)["geometry"].update(resized_wh=[9, 5], pad_ltrb=[2, 1, 2, 2])
        p.put(side, "resized", p.image()[1:6, 2:11])
        image = p.image()
        if side == "c":
            image[:] = rng.integers(0, 2 + seed, size=image.shape, dtype="u1")
        p.put(side, "letterbox", image)
    _, trial, _ = export(p, 1)
    zone = trial["cases"][0]["padding"]
    assert zone["status"] == "CONTENT_DIFF"
    info = trial["cases"][0]["fp16"]
    residual = np.abs(cand.astype("f8") - ref.astype("f2").astype("f8"))
    assert info["max_abs"] == float(residual.max())
    assert info["different_elements"] == int(
        (residual > p.policy["atol"] + p.policy["rtol"] * np.abs(ref.astype("f8"))).sum()
    )
