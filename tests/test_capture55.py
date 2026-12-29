"""Run the published CPU recipe, checking real bytes independently of the comparator."""

import os
import subprocess

import numpy as np
from test_protocol import BIN, ROOT, load, sha, validate


def test_two_capture_producers_and_repair(tmp_path):
    script = ROOT / "examples/capture55/run.sh"
    dest = tmp_path / "-记录 'a b' [1]"
    args = [script, dest]
    env = dict(os.environ, PIXELAUDIT_BIN=str(BIN))
    subprocess.run(args, env=env, cwd=tmp_path, timeout=120, check=True)
    y, x = np.indices((7, 13))
    rgb = np.stack((4 + x, 50 + y, 120 + x + y), axis=-1).astype("uint8")
    bgr = rgb[:, :, ::-1]
    (source,) = (dest / "originals").iterdir()
    seen = set()
    for name in ("reference", "previous", "candidate"):
        run = dest / name
        manifest = load(run / "run.json")
        validate("run", manifest)
        assert manifest["suite_sha256"] == sha((dest / "suite.json").read_bytes())
        assert manifest["run_id"] not in seen
        seen.add(manifest["run_id"])
        (case,) = manifest["cases"]
        assert case["source_sha256"] == sha(source.read_bytes())
        assert case["id"] == source.stem
        stages = case["stages"]
        assert set(stages) == {"decoded", "resized", "letterbox", "model_input"}
        for stage, record in stages.items():
            path = run / record["file"]
            actual = np.load(path, allow_pickle=False)
            assert sha(path.read_bytes()) == record["sha256"]
            assert list(actual.shape) == record["shape"]
            assert actual.dtype.str == record["dtype"]
            if stage == "model_input":
                planes = bgr if name == "previous" else rgb
                expected = planes.transpose(2, 0, 1)[None].astype("<f4") / np.float32(255)
                assert record["channels"] == ("BGR" if name == "previous" else "RGB")
            else:
                expected = bgr
                assert record["channels"] == "BGR"
            np.testing.assert_array_equal(actual, expected, strict=True)
            # All three uint8 planes are packed, with no trailing allocation or row bytes.
            assert path.read_bytes()[128:] == expected.tobytes(order="C")
    results = {}
    for name, status, rc in (
        ("before", "DIFF", 1),
        ("good", "PASS", 0),
        ("missing", "INCOMPLETE", 2),
        ("restored", "PASS", 0),
    ):
        item = results[name] = load(dest / f"{name}.json")
        validate("answer-v2", item)
        assert (item["status"], item["exit_code"]) == (status, rc)
        assert item["originals"]["verified"] == 1
        assert item["review_sha256"] == sha((dest / name / "review.json").read_bytes())
    (gap,) = results["missing"]["focus"]["items"]
    assert gap["gaps"] == [dict(stage="decoded", side="cand", reason="MISSING")]
    assert gap["current"]["final_input"] == "PASS"
    (restored,) = results["restored"]["focus"]["items"]
    assert restored["change"] == "resolved"
    assert restored["previous"]["model_input"]["nonzero_elements"] == 2 * 7 * 13
    assert restored["previous"]["model_input"]["over_tolerance_pixels"] == 7 * 13
    assert restored["current"]["model_input"]["nonzero_elements"] == 0
    (contract,) = restored["contracts"]
    assert (contract["side"], contract["field"], contract["previous"], contract["current"]) == (
        "cand",
        "channels",
        "BGR",
        "RGB",
    )
    assert results["restored"]["checks"]["history"] == "RECOMPUTED"
    assert results["restored"]["checks"]["build"] == "NOT_VERIFIED"

    def tree():
        return {p: sha(p.read_bytes()) for p in dest.rglob("*") if p.is_file()}

    prior = tree()
    assert subprocess.run(args, env=env, cwd=tmp_path, timeout=30).returncode != 0
    assert tree() == prior
