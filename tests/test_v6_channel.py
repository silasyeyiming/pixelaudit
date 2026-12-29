"""Independent channel permutations, including cases where the trial must abstain."""

import itertools
import json

import numpy as np
import pytest
from test_protocol import Pair, invoke, load, sha, validate
from test_spatial import verify

ORDERS = list(itertools.permutations(range(3)))
REVERSE = [2, 1, 0]


def fixtures():
    y, x = np.indices((8, 12))
    ramps = [(23 * x + 3 * y) % 60, (5 * x + 29 * y) % 60 + 92, (7 * x + 19 * y) % 60 + 190]
    a = np.stack(ramps, axis=2).astype(np.uint8)
    b = a[..., ::-1].copy()
    yield "reverse", a, b, None, 0, 0
    green = b.copy()
    green[3, 7, 1] -= 1
    yield "green", a, green, None, 9, 0.125
    noise = b.copy()
    noise[::2, ::2] ^= 1  # 24 separate islands, tied peaks
    yield "noise", a, noise, None, 0, 0
    yield "shift", a, np.roll(b, 1, axis=1), "LARGE_RESIDUAL", 0, 0
    spike = b.copy()
    spike[0, 0, 1] += 6
    yield "spike", a, spike, "LARGE_RESIDUAL", 0, 0
    yield "identity", a, a, "NO_ORIGINAL_EXCEEDANCE", 0, 0
    yield "identity_noise", a, noise[..., ::-1], "IDENTITY_BEST", 0, 0
    yield "tiny", a[:3, :5], b[:3, :5], "TOO_FEW_PIXELS", 0, 0
    yield "line", a[:, 0:1].repeat(3, axis=0), b[:, 0:1].repeat(3, axis=0), "TOO_FEW_PIXELS", 0, 0
    yield "minimum", a[:4, :4], b[:4, :4], None, 0, 0
    flat = np.full_like(a, [0, 128, 255])
    yield "flat", flat, flat[..., ::-1], "LOW_TEXTURE", 0, 0
    dot = flat[..., ::-1].copy()
    dot[0, 0, 1] = 127
    yield "flat_green", flat, dot, "LOW_TEXTURE", 0, 0
    gray = a[..., 0:1].repeat(3, axis=2)
    yield "gray", gray, gray, "SIMILAR_CHANNELS", 0, 0
    close = gray + np.array([0, 1, 2], dtype=np.uint8)
    yield "similar", close, close[..., ::-1], "SIMILAR_CHANNELS", 0, 0
    repeated = a.copy()
    repeated[..., 1] = repeated[..., 0]
    yield "repeated", repeated, repeated[..., ::-1], "SIMILAR_CHANNELS", 0, 0
    # Equal representation of original and reversed pixels. Both images have texture.
    paired = np.tile(a[:4], (2, 1, 1))
    half = paired.copy()
    half[4:] = paired[4:, :, ::-1]
    yield "tie", paired, half, "TIED", 0, 0
    slight = half.copy()
    slight[0, 0] = paired[0, 0, ::-1]
    yield "small_gap", paired, slight, "SMALL_GAP", 0, 0
    weak = a.copy()
    weak[..., 1] = weak[..., 0] + 16
    yield "weak", weak, weak[..., [1, 0, 2]] + 2, "WEAK_IMPROVEMENT", 0, 0

    signed = (a.astype(np.float32) - 128) / 128
    for perm in ORDERS[1:]:
        yield "fp" + "".join(map(str, perm)), signed, signed[..., perm], None, 0, 0
    blurred = signed[..., ::-1] + np.where(y % 2, 1, -1)[..., None].astype(np.float32) / 1024
    yield "blurred", signed, blurred, None, 0, 0
    boundary = signed[..., ::-1].copy()
    boundary[0, 0, 2] += 1 / 128  # reference -1, exactly atol + rtol * abs(ref)
    yield "boundary", signed, boundary, None, 1 / 256, 1 / 256
    over = boundary.copy()
    over[4, 2, 2] -= 1 / 128
    yield "over", signed, over, None, 1 / 256, 1 / 256
    yield "covered", signed, signed[..., ::-1], "NO_ORIGINAL_EXCEEDANCE", 2, 0


def coordinate(mask):
    if not np.any(mask):
        return None
    y, x, c = map(int, np.argwhere(mask)[0])
    return [x, y, c]


def table(a, b, atol, rtol):
    """Compute independent dense reductions in logical HWC order."""
    if a.dtype == np.uint8:
        atol = rtol = 0
    reference = a.astype(float)
    rows = []
    for perm in ORDERS:
        delta = np.abs(reference - b[..., perm].astype(float))
        over = delta > atol + rtol * np.abs(reference)
        peak = float(delta.max())
        rows.append(
            dict(
                order=list(perm),
                mean_abs=float(delta.mean()),
                max_abs=peak,
                max_at_xyc=coordinate(delta == peak) if peak else None,
                nonzero_elements=np.count_nonzero(delta),
                first_nonzero_xyc=coordinate(delta),
                over_tolerance_elements=np.count_nonzero(over),
                over_tolerance_pixels=np.count_nonzero(over.any(axis=2)),
                first_over_xyc=coordinate(over),
            )
        )
    return rows


def save_pair(root, a, b, layout, atol, rtol):
    for name, v in (("a", a), ("b", b)):
        packed = {"hwc": v, "nhwc": v[None], "nchw": v.transpose(2, 0, 1)[None]}[layout]
        np.save(root / name, np.ascontiguousarray(packed), allow_pickle=False)
    return "diff", "a.npy", "b.npy", "--layout", layout, "--atol", str(atol), "--rtol", str(rtol)


def files(root):
    return {p.name: sha(p.read_bytes()) for p in root.iterdir()}


def output(root, code, args, flag):
    run = invoke(code, *args, flag, cwd=root)
    assert not run.stderr
    doc = json.loads(run.stdout)
    assert doc["exit_code"] == code and doc["status"] == ("DIFF" if code else "PASS")
    if flag == "--answer=3":
        validate("answer-v3", doc)
        assert doc["operation_status"] == "OK" and doc["command"] == "diff"
    return doc


CASES = list(fixtures())


@pytest.mark.parametrize("name,a,b,reason,atol,rtol", CASES, ids=[row[0] for row in CASES])
@pytest.mark.parametrize("layout", ["hwc", "nhwc", "nchw"])
def test_channel_accounting(tmp_path, name, a, b, reason, atol, rtol, layout):
    args = save_pair(tmp_path, a, b, layout, atol, rtol)
    before = files(tmp_path)
    rows = table(a, b, atol, rtol)
    raw = rows[0]
    code = int(raw["over_tolerance_elements"] > 0)
    exact = [r["order"] for r in rows[1:] if r["over_tolerance_elements"] == 0] if code else []
    old = output(tmp_path, code, args, "--json")
    agent = output(tmp_path, code, args, "--agent")
    assert (
        old.get("compatible_candidate_orders", []) == exact == agent["compatible_candidate_orders"]
    )
    assert "channel_trial" not in old and "channel_trial" not in agent
    assert old["result"]["metrics"]["different_elements"] == raw["over_tolerance_elements"]
    assert old["result"]["metrics"]["max_at_xyc"] == raw["max_at_xyc"]
    assert old["result"]["metrics"]["max_abs"] == raw["max_abs"]
    doc = output(tmp_path, code, args, "--answer=3")
    assert files(tmp_path) == before
    assert doc["ref"]["sha256"] == before["a.npy"]
    assert doc["cand"]["sha256"] == before["b.npy"]
    assert doc["compatible_candidate_orders"] == exact
    assert doc["exact_channel_matches"] == (
        [r["order"] for r in rows[1:] if r["nonzero_elements"] == 0] if code else []
    )
    for key, value in raw.items():
        if key not in ("order", "first_nonzero_xyc"):
            assert doc["numeric"][key] == value
    trial = doc["channel_trial"]
    assert trial["diagnostic_only"] is True
    # Retain all locked development gates. Even when none reject, the
    # independent shift counterexample requires abstention for every input.
    assert trial["reason"] == (reason or "NON_IDENTIFIABLE")
    assert trial["status"] == "ABSTAIN"
    assert trial["orders"] == rows
    ordered = sorted(rows, key=lambda row: row["mean_abs"])
    gap = ordered[1]["mean_abs"] - ordered[0]["mean_abs"]
    assert trial["runner_up_gap_mae"] == pytest.approx(gap)
    info = trial["information"]
    scale = 255 if a.dtype == np.uint8 else max(1, float(np.abs(a).max()), float(np.abs(b).max()))
    assert info["scale"] == scale and info["pixels"] == a.size // 3
    if a.dtype == np.uint8:
        atol = rtol = 0
    assert (info["atol"], info["rtol"]) == (atol, rtol) == (doc["atol"], doc["rtol"])
    for side, image in (("ref", a), ("cand", b)):
        v = image.astype(float)
        pair = np.abs(v - np.roll(v, 1, axis=-1)).mean(axis=(0, 1))
        assert info[side]["min_std"] == pytest.approx(v.std(axis=(0, 1)).min())
        assert info[side]["min_pair_mae"] == pytest.approx(pair.min())
    best = ordered[0]["order"] if gap > 1e-12 * scale else None
    assert trial["best_order"] == best
    assert trial["candidate_order"] is None
    if best is None:
        assert trial["residual_spatial"] is None
    else:
        verify(a, b[..., best], atol, rtol, trial["residual_spatial"])
    if name in ("green", "flat_green", "shift"):
        assert not exact and best == REVERSE
        assert ordered[0]["over_tolerance_elements"] == (a.size if name == "shift" else 1)
        assert "probe color" in trial["next_step"] and "probe rounding" in trial["next_step"]


@pytest.mark.parametrize(
    "reason",
    ["NONFINITE", "SHAPE_MISMATCH", "LAYOUT_MISMATCH", "DTYPE_MISMATCH"],
)
def test_channel_unavailable(tmp_path, reason):
    a = np.zeros((1, 3, 9, 3), dtype=np.float32)
    b = a.copy()
    if reason == "NONFINITE":
        b.flat[-1] = np.inf
    elif reason == "SHAPE_MISMATCH":
        b = b[:, :, :-1]
    elif reason == "DTYPE_MISMATCH":
        b = b.astype(np.uint8)
    np.save(tmp_path / "a", a, allow_pickle=False)
    np.save(tmp_path / "b", b, allow_pickle=False)
    cand = "nhwc" if reason == "LAYOUT_MISMATCH" else "nchw"
    args = ("diff", "a.npy", "b.npy", "--ref-layout", "nchw", "--cand-layout", cand)
    doc = output(tmp_path, 1, args, "--answer=3")
    assert doc["numeric"]["relation"] == "UNAVAILABLE" and doc["exact_channel_matches"] == []
    trial = doc["channel_trial"]
    assert trial["status"] == "UNAVAILABLE" and trial["reason"] == reason
    assert trial["orders"] == [] and trial["diagnostic_only"] is True
    for key in (
        "best_order",
        "runner_up_gap_mae",
        "candidate_order",
        "residual_spatial",
        "information",
    ):
        assert trial[key] is None


def test_reject_single_channel_at_parser(tmp_path):
    np.save(tmp_path / "mono", np.zeros((16, 16, 1), np.uint8), allow_pickle=False)
    run = invoke(2, "diff", "mono.npy", "mono.npy", "--answer=3", cwd=tmp_path)
    doc = json.loads(run.stdout)
    validate("answer-v3", doc)
    assert doc["status"] == "ERROR" and "channel_trial" not in doc


def test_fp32_nearly_tied_scores_have_no_selected_region(tmp_path):
    _, ref, cand, *_ = next(row for row in CASES if row[0] == "tie")
    a = ref.astype(np.float32) / 256
    b = cand.astype(np.float32) / 256
    b[0, 0, 0] = 2**-36
    rows = sorted(table(a, b, 0, 0), key=lambda r: r["mean_abs"])
    gap = rows[1]["mean_abs"] - rows[0]["mean_abs"]
    assert 0 < gap < 1e-12
    args = save_pair(tmp_path, a, b, "nchw", 0, 0)
    trial = output(tmp_path, 1, args, "--answer=3")["channel_trial"]
    assert trial["status"] == "ABSTAIN" and trial["reason"] == "TIED"
    assert trial["runner_up_gap_mae"] == gap
    assert trial["best_order"] is trial["candidate_order"] is trial["residual_spatial"] is None


@pytest.mark.parametrize("name", ["identity", "green", "flat_green", "boundary", "shift", "tie"])
def test_terminal_preserves_original_and_labels_diagnostics(tmp_path, name):
    _, a, b, reason, atol, rtol = next(row for row in CASES if row[0] == name)
    args = save_pair(tmp_path, a, b, "hwc", atol, rtol)
    p = invoke(int(name != "identity"), *args, cwd=tmp_path)
    assert not p.stdout
    text = p.stderr.decode()
    if name == "identity":
        assert "PASS" in text and "只读通道试算" not in text
        return
    assert "DIFF" in text and "原判定不变" in text and "只读通道试算" in text
    assert "弃权" in text and "待核候选" not in text
    if reason is None:
        assert "几何错位" in text
    assert "probe color" in text and "null" not in text
    if name == "green":
        assert "[7,3,1]" in text and "[7,3,8,4]" in text
    if name == "boundary":
        assert "非零 1 标量，超差 0 标量" in text


@pytest.mark.parametrize("moved", [False, True], ids=["border", "shifted_content"])
def test_stage_profiles_geometry_and_final_input_are_separate(tmp_path, moved):
    """A decode perturbation is not evidence of downstream propagation."""
    p = Pair(tmp_path, size=(12, 8))
    p.suite["kind"] = "synthetic"
    for side in ("r", "c"):
        p.runs[side]["producer"]["kind"] = "synthetic"
        height = 5 if moved and side == "c" else 6
        p.item(side)["geometry"] = {
            "evidence": "synthetic",
            "resized_wh": [12, height],
            "pad_ltrb": [0, 1, 0, 7 - height],
        }
        p.put(side, "resized", p.image()[:height])
    decoded = p.image()
    decoded[2, 4, 1] = 1
    canvas = p.image()
    edge_y = 6 if moved else 7
    canvas[edge_y, :, 0] = 2
    final = p.tensor()
    if moved:
        final[0, 1, 6, :] = 0.25
    p.put("c", "decoded", decoded)
    p.put("c", "letterbox", canvas)
    p.put("c", "model_input", final)
    p.prepare()
    args = (
        "compare",
        "--ref",
        "r",
        "--cand",
        "c",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--answer=3",
        "--explain",
        "-o",
        "audit",
    )
    doc = json.loads(invoke(1, *args, cwd=tmp_path).stdout)
    validate("answer-v3", doc)
    current = doc["focus"]["items"][0]["current"]
    assert current["first_numeric"] == "decoded"
    assert current["final_input"] == ("DIFF" if moved else "PASS")
    assert current["stages"]["decoded"]["numeric"]["max_at_xyc"] == [4, 2, 1]
    assert current["stages"]["letterbox"]["numeric"]["max_at_xyc"] == [0, edge_y, 0]
    assert current["stages"]["model_input"]["numeric"]["max_at_xyc"] == (
        [0, 6, 1] if moved else None
    )
    assert doc["checks"]["propagation"] == "NOT_CHECKED"
    g = current["geometry"]
    assert g["ref"]["valid_xyxy_exclusive"] == [0, 1, 12, 7]
    assert g["cand"]["valid_xyxy_exclusive"] == [0, 1, 12, 6 if moved else 7]
    padding = doc["padding_trials"][0]["current"]
    if moved:
        assert g["relation"] == "CONFLICT" and padding["reason"] == "GEOMETRY_MISMATCH"
    else:
        assert g["relation"] == "AGREE"
        assert padding["regions"]["bottom"]["different_pixels"] == 12
        assert padding["regions"]["content"]["different_pixels"] == 0
    profiles = load(tmp_path / "audit/analysis.json")["cases"]["s-41"]
    verify(p.image(), decoded, 0, 0, profiles["decoded"])
    verify(p.image(), canvas, 0, 0, profiles["letterbox"])
    verify(p.image(), final[0].transpose(1, 2, 0), p.policy["atol"], 0, profiles["model_input"])
    assert profiles["letterbox"]["regions"][0]["bbox_xyxy"] == [0, edge_y, 12, edge_y + 1]
    lookup = invoke(
        1, "inspect", "audit", "--answer=3", "--expect", doc["review_sha256"], cwd=tmp_path
    )
    checked = json.loads(lookup.stdout)
    assert checked["focus"]["items"] == doc["focus"]["items"]
    assert checked["padding_trials"] == doc["padding_trials"]


def test_phase_shift_alone_can_create_a_false_color_minimum(tmp_path):
    # Construct a different counterexample from the held-out stress test.
    # Spatial reflection shifts the stripe phase. No channel is ever permuted.
    x = np.arange(42, dtype=np.uint8)
    left = np.where(x % 2, 45, 170) + x
    right = np.where(x % 2, 170, 45) + x
    a = np.tile(np.stack([left, 94 + x, right], axis=-1).astype(np.uint8), (12, 1, 1))
    b = a[:, np.r_[1, np.arange(41)], :].copy()
    args = save_pair(tmp_path, a, b, "hwc", 0, 0)
    doc = output(tmp_path, 1, args, "--answer=3")
    trial = doc["channel_trial"]
    assert trial["orders"] == table(a, b, 0, 0)
    assert trial["best_order"] == [2, 1, 0]
    assert trial["orders"][-1]["mean_abs"] == 1
    assert trial["orders"][-1]["over_tolerance_pixels"] == 12 * 42
    assert trial["candidate_order"] is None and trial["status"] == "ABSTAIN"
    assert trial["reason"] == "NON_IDENTIFIABLE" and doc["exact_channel_matches"] == []
    assert doc["status"] == "DIFF" and doc["exit_code"] == 1


def test_tolerance_compatible_is_not_zero_residual(tmp_path):
    a = (np.arange(60, dtype="<f4").reshape(4, 5, 3) - 30) / 64
    b = a[..., ::-1].copy()
    b[2, 1, 1] += np.float32(2**-13)
    args = save_pair(tmp_path, a, b, "hwc", 2**-12, 0)
    doc = output(tmp_path, 1, args, "--answer=3")
    assert doc["compatible_candidate_orders"] == [[2, 1, 0]]
    assert doc["exact_channel_matches"] == []
    row = doc["channel_trial"]["orders"][-1]
    assert row["nonzero_elements"] == 1 and row["over_tolerance_elements"] == 0
