"""Read back an incomplete batch without mistaking failed declarations for measurements."""

import numpy as np
import pytest
from test_protocol import invoke, load, sha, write
from test_v52_inspect import prepare, read
from test_v52_originals import fixture


@pytest.mark.parametrize("side,index,role", [("r", 1, "ref"), ("c", 0, "cand")])
@pytest.mark.parametrize("problem", ["declared", "actual", "missing", "layout"])
def test_unreadable_resize_preserves_peer_and_other_samples(tmp_path, side, index, role, problem):
    # The fixture reverses the reference run. Sample #1 is always "a".
    p = fixture(tmp_path, ("a", "b"))
    meta = p.item(side, index)["stages"]["resized"]
    if problem == "actual":
        p.put(side, "resized", np.zeros((4, 5, 4), dtype=np.uint8), index=index)
    elif problem == "layout":
        # Invalid declared layout. Reinterpreting the shape as HWC would imply
        # an unrelated physical extent.
        meta.update(layout="NCHW", shape=[5, 4, 3])
    else:
        meta["shape"] = [4, 5, 4]
        if problem == "missing":
            meta["file"] = "data/not-present.npy"
    out = tmp_path / "out"
    flags = [] if problem == "actual" else ["--no-html"]
    invoke(2, "compare", "--batch", prepare(p), "--agent", *flags, "-o", out)
    reason = "MISSING" if problem == "missing" else "SCHEMA"
    stage = load(out / "report.json")["cases"][0]["stages"]["resized"]
    assert stage["codes"] == [reason] and stage["metrics"] is None
    review = sha((out / "review.json").read_bytes())
    first, second = read(out, 2, "--all", "--expect", review)["cases"]
    assert first["status"] == "INCOMPLETE"
    assert first["attachments"][role]["gaps"]["resized"] == dict(state="FAILED", reason=reason)
    assert second["status"] == "PASS"
    assert read(out, 2, "--sample", 2)["cases"] == [second]


@pytest.mark.parametrize(
    "failure,field,shape",
    [
        ("schema", "ref_shape", [5, 4, 3]),  # The peer's observation is still binding.
        ("schema", "cand_shape", [0, 5, 4]),  # Impossible even as a declaration.
        ("hash", "cand_shape", [5, 4, 3]),  # Layout must be valid before hash is checked.
    ],
)
def test_incomplete_resize_does_not_excuse_impossible_extents(tmp_path, failure, field, shape):
    p = fixture(tmp_path, ("a",))
    meta = p.item("c")["stages"]["resized"]
    if failure == "hash":
        meta["sha256"] = "0" * 64
    else:
        meta["shape"] = [4, 5, 4]
    out = tmp_path / "out"
    invoke(2, "compare", "--batch", prepare(p), "--no-html", "-o", out)
    report = load(out / "report.json")
    report["cases"][0]["stages"]["resized"][field] = shape
    digest = write(out / "report.json", report)
    review = load(out / "review.json")
    review["report_sha256"] = digest
    for name in ("explain", "attachments"):
        path = out / f"{name}.json"
        doc = load(path)
        doc["report_sha256"] = digest
        review[f"{name}_sha256"] = write(path, doc)
    pin = write(out / "review.json", review)
    read(out, 2, "--expect", pin, fail="REPORT_MISMATCH")
