"""Rebuild the paired example with a real CLI, then verify it from independent facts."""

import json
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image
from test_live import LOCAL
from test_protocol import BIN, GOLD, ROOT, load, sha, validate

from examples import y499

STAGES = ("decoded", "resized", "letterbox", "model_input")
BANDS = [(28, 78, 146), (25, 157, 149), (247, 185, 63), (220, 86, 77)]
SOURCE = "16b22b760c4ddaf303692d1b8cccf1b9d8cba1a6fe18f3c794ba93cc56aa77ca"
SCRIPT = ROOT / "examples/y499.py"


def stored(path):
    return sha(path.read_bytes())


def check_arrays(root):
    """No CLI, comparator, product fixture generator, or inferred metric supplies expectations."""
    assert stored(root / "originals/bands-719.png") == SOURCE
    assert stored(root / "suite.json") == stored(GOLD / "suite.json")
    assert stored(root / "policy.json") == stored(GOLD / "full.json")
    assert load(root / "policy.json")["atol"] == 1e-6
    palette = np.array(BANDS, dtype="uint8")
    source_row = palette.repeat(320, axis=0)
    with Image.open(root / "originals/bands-719.png") as image:
        assert image.size == (1280, 719)
        np.testing.assert_array_equal(
            np.asarray(image), np.broadcast_to(source_row, (719, 1280, 3))
        )
    assert 719 * 640 / 1280 == 359.5
    for name, golden, height in (
        ("reference", "A", 360),
        ("fault", "B", 359),
        ("fixed", "C", 360),
        ("missing", "E", 360),
    ):
        folder = root / name
        run = load(folder / "run.json")
        validate("run", run)
        assert run["run_id"] == name and run["suite_sha256"] == stored(root / "suite.json")
        (case,) = run["cases"]
        assert case["source_sha256"] == SOURCE
        pad = (640 - height) // 2
        assert case["geometry"] == {
            "resized_wh": [640, height],
            "pad_ltrb": [0, pad, 0, 640 - height - pad],
            "evidence": "synthetic",
        }
        canvas = np.full((640, 640, 3), 114, np.uint8)
        resized = np.broadcast_to(palette.repeat(160, axis=0), (height, 640, 3))
        canvas[140 : 140 + height] = resized
        expected = {
            "decoded": np.broadcast_to(source_row[:, ::-1], (719, 1280, 3)),
            "resized": resized[:, :, ::-1],
            "letterbox": canvas[:, :, ::-1],
        }
        if name != "missing":
            expected["model_input"] = (canvas.transpose(2, 0, 1)[None] / 255.0).astype("<f4")
        assert set(case["stages"]) == set(expected)
        assert {p.stem for p in (folder / "data").iterdir()} == set(expected)
        for stage, oracle in expected.items():
            entry = case["stages"][stage]
            file = folder / entry["file"]
            assert entry["sha256"] == stored(file)
            assert entry["channels"] == ("RGB" if stage == "model_input" else "BGR")
            assert entry["layout"] == ("NCHW" if stage == "model_input" else "HWC")
            actual = np.load(file, allow_pickle=False)
            assert actual.flags.c_contiguous
            np.testing.assert_array_equal(actual, oracle, strict=True)
            old = np.load(GOLD / golden / entry["file"], allow_pickle=False)
            np.testing.assert_array_equal(actual, old, strict=True)
            # np.save and the golden writer use different punctuation in a valid NPY header.
            raw = file.read_bytes()
            assert raw[10 + int.from_bytes(raw[8:10], "little") :] == old.tobytes(order="C")


def check_error_row(root):
    for stage, channel, peak in (("letterbox", 2, 133), ("model_input", 0, 0.52156862616539)):
        a, b = [
            np.load(root / side / f"data/{stage}.npy", allow_pickle=False)
            for side in ("reference", "fault")
        ]
        if stage == "model_input":
            a, b = [t[0].transpose(1, 2, 0) for t in (a, b)]
        delta = np.abs(a.astype(float) - b.astype(float))
        mask = delta > (1e-6 if stage == "model_input" else 0)
        expected = np.zeros((640, 640), dtype=bool)
        expected[499, :] = True
        np.testing.assert_array_equal(mask.any(axis=-1), expected)
        assert np.count_nonzero(mask) == 1920
        y, x, c = np.unravel_index(np.argmax(delta), delta.shape)
        assert [x, y, c] == [320, 499, channel] and delta.max() == peak
        stored_row = load(root / "row-check.json")[stage]
        assert stored_row == dict(
            rows=[499],
            pixels=640,
            elements=1920,
            max_at_xyc=[320, 499, channel],
            max_abs=peak,
            ref_at_peak=a[499, 320].tolist(),
            cand_at_peak=b[499, 320].tolist(),
        )


def check_downstream(root):
    item = load(root / "downstream.json")
    assert item["synthetic"] is True and item["model_executed"] is False
    for side in ("reference", "fixed"):
        assert item["input_sha256"][side] == stored(root / side / "data/model_input.npy")
        assert item["canvas_xyxy"][side] == [320, 140, 480, 500]
    assert item["input_sha256"]["reference"] == item["input_sha256"]["fixed"]
    assert item["source_xyxy"] == [640, 0, 960, 719]
    assert item["wrong_source_xyxy"] == [640, 157.28125, 960, 561.71875]
    assert (item["wrong_source_xyxy"][3] - item["wrong_source_xyxy"][1]) / 719 == 0.5625


def check_reports(root):
    for name, expected in (
        ("fault", ["PASS", "DIFF", "DIFF", "DIFF"]),
        ("fixed", ["PASS"] * 4),
        ("missing", ["PASS", "PASS", "PASS", "INCOMPLETE"]),
    ):
        folder = root / ("report-" + name)
        raw = load(folder / "report.json")
        validate("report-v2", raw)
        (png,) = raw["originals"]["cases"]
        assert png["sha256"] == SOURCE and png["decoded"] and png["size_match"]
        assert png["suite_match"] and png["ref_match"] == png["cand_match"] == "MATCH"
        status = expected[-1]
        code = {"DIFF": 1, "PASS": 0, "INCOMPLETE": 2}[status]
        assert raw["status"] == status and raw["exit_code"] == code
        assert raw["ref_sha256"] == stored(root / "reference/run.json")
        assert raw["cand_sha256"] == stored(root / name / "run.json")
        assert raw["scope"] == "synthetic" and (folder / "index.html").is_file()
        (row,) = raw["cases"]
        assert row["final_input"] == status
        stages = row["stages"]
        assert [stages[s]["status"] for s in STAGES] == expected
        if name == "fault":
            assert row["first_diff"] == "resized" and stages["resized"]["metrics"] is None
            assert stages["resized"]["codes"] == ["SHAPE"]
            assert stages["letterbox"]["codes"] == ["GEOMETRY", "VALUE"]
            assert stages["model_input"]["codes"] == ["VALUE"]
            for stage, channel, peak in (
                ("letterbox", 2, 133),
                ("model_input", 0, 0.52156862616539),
            ):
                m = stages[stage]["metrics"]
                assert m["max_at_xyc"] == [320, 499, channel] and m["max_abs"] == peak
                assert (m["different_pixels"], m["different_elements"]) == (640, 1920)
        if name == "fixed":
            assert all(s["metrics"]["max_abs"] == 0 for s in stages.values())
            changes = load(folder / "changes.json")
            validate("changes", changes)
            assert changes["previous_sha256"] == stored(root / "report-fault/report.json")
            assert changes["current_sha256"] == stored(folder / "report.json")
            assert changes["cases"] == [{"id": "bands-719", "change": "resolved"}]
            assert changes["environment_changes"] == ["rounding=truncate -> nearest-even"]
        if name == "missing":
            assert stages["model_input"]["metrics"] is None
            assert stages["model_input"]["cand_codes"] == ["MISSING"]
        answer = load(root / (name + ".json"))
        assert answer["status"] == status and answer["exit_code"] == code
        assert answer["review_sha256"] == stored(folder / "review.json")
        assert answer["report_sha256"] == stored(folder / "report.json")
        assert answer["originals"]["verified"] == 1
        assert answer["read_status"] == "OK" and answer["captures_rechecked"] is False
        assert answer["checks"]["history"] == ("RECOMPUTED" if name == "fixed" else "NONE")
        assert answer["checks"]["within_side_continuity"] == "NOT_CHECKED"
        assert answer["decision"] == ("SYNTHETIC_ONLY" if name == "fixed" else "HOLD")


def test_candidate_changes_with_the_source_and_rounds_half_to_even(tmp_path):
    # No reference directory or precomputed array is available here.
    source = tmp_path / "alternative.png"
    for height, wanted in ((721, 360), (723, 362)):
        image = Image.new("RGB", (1280, height), (height - 720, 52, 93))
        image.save(source)
        fault = y499.candidate(source, truncate=True)
        fixed = y499.candidate(source, truncate=False)
        assert fault[1].shape == (height // 2, 640, 3)
        assert fixed[1].shape == (wanted, 640, 3)
        assert fixed[3][0, 0, 320, 1] == np.float32((height - 720) / 255)


@pytest.mark.parametrize("version", ["2", "3"])
def test_paired_example_and_live_readbacks(tmp_path, version):
    root = tmp_path / "-复验 synthetic"
    options = ["--answer-version", "2"] if version == "2" else []
    cmd = [sys.executable, "-I", "-B", SCRIPT, "--binary", BIN, "--out", root, *options]
    p = subprocess.run(cmd, env=LOCAL, cwd=tmp_path, capture_output=True, timeout=120)
    assert p.returncode == 0, (p.stdout, p.stderr)
    manifest = load(root / "manifest.json")
    assert manifest["generation_order"] == ["fault", "fixed", "missing", "reference"]
    assert manifest["binary_sha256"] == stored(BIN) and manifest["generator_sha256"] == stored(
        SCRIPT
    )
    assert [s["exit_code"] for s in manifest["commands"]] == [1, 1, 0, 0, 2, 2]
    assert manifest["answer_version"] == version
    check_arrays(root)
    check_error_row(root)
    check_downstream(root)
    check_reports(root)
    for name in ("fault", "fixed", "missing"):
        answer = load(root / (name + ".json"))
        validate("answer-v" + version, answer)
        assert answer["format"] == "pixelaudit.answer/" + version
        assert answer == json.loads((root / "commands" / (name + "-read.stdout")).read_bytes())
        if version == "3":
            (row,) = answer["focus"]["items"]
            assert answer["checks"]["model_effect"] == "NOT_CHECKED"
            assert answer["checks"]["propagation"] == "NOT_CHECKED"
            current = row["current"]
            if name == "fault":
                assert current["first_numeric"] == "letterbox"
                assert current["first_contract"] == "resized"
                assert current["stages"]["resized"]["numeric"]["relation"] == "UNAVAILABLE"
            if name == "fixed":
                assert row["change"] == "resolved"
                assert all(s["numeric"]["relation"] == "EQUAL" for s in current["stages"].values())
                assert row["issues"] and all(
                    i["change"] == "NO_LONGER_OBSERVED" for i in row["issues"]
                )
            if name == "missing":
                assert current["stages"]["model_input"]["coverage"] == "REQUIRED_MISSING"
    before = stored(root / "manifest.json")
    again = subprocess.run(cmd, env=LOCAL, cwd=tmp_path, capture_output=True, timeout=30)
    assert again.returncode != 0 and stored(root / "manifest.json") == before
    entries = {
        f.relative_to(root).as_posix(): stored(f)
        for f in root.rglob("*")
        if f.is_file() and f.name != "manifest.json"
    }
    assert manifest["sha256"] == entries
