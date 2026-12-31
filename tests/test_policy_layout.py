"""What-if spatial alignment must neither mask nor relax a physical ABI failure."""

import json

import numpy as np
import pytest
from test_policy_inputs import audit, config
from test_protocol import Pair, invoke, load, write


def cross(root, *, swap=False, delta=0.0, size=(5, 4)):
    p = Pair(root, size=size)
    layout = "NCHW" if swap else "NHWC"
    config(p, layout)
    left = np.linspace(-2, 2, num=p.w * p.h * 3, dtype="<f4").reshape(1, p.h, p.w, 3)
    right = left.copy()
    right.flat[-1] += delta
    files = []
    for side, data, kind in [("r", left, layout), ("c", right, "NHWC" if swap else "NCHW")]:
        files.append(
            p.put(
                side,
                "model_input",
                data if kind == "NHWC" else data.transpose(0, 3, 1, 2),
                layout=kind,
            )
        )
    return p, files


@pytest.mark.parametrize("swap", [True, False])
@pytest.mark.parametrize("size", [(3, 3), (5, 4)])
@pytest.mark.parametrize(
    "delta,status", [(0.0, "EXACT"), (0.125, "WITHIN_TOLERANCE"), (0.5, "RESIDUAL")]
)
def test_cross_layout_trial_preserves_the_official_result(tmp_path, swap, size, delta, status):
    p, files = cross(tmp_path, swap=swap, delta=delta, size=size)
    stage = audit(p, 1)
    assert stage["metrics"] is None and "ABI" in stage["codes"]
    trial = load(p.out / "explain.json")["cases"][0]["layout_trial"]
    assert trial == load(p.out / "review.json")["cases"][0]["explain"]["layout_trial"]
    assert trial["status"] == status and trial["diagnostic_only"] is True
    assert trial["wh"] == list(size)
    assert trial["max_abs"] == delta
    assert trial["different_pixels"] == trial["different_elements"] == int(delta > 0.2)
    assert trial["nonzero_elements"] == int(delta > 0)
    endpoint = [size[0] - 1, size[1] - 1, 2]
    assert trial["max_at_xyc"] == (endpoint if delta else None)
    assert trial["first_over_xyc"] == (endpoint if delta > 0.2 else None)
    assert trial["ref_layout"] == p.policy["model_input"]["layout"]
    assert trial["cand_layout"] != trial["ref_layout"]
    args = [
        "diff",
        *files,
        "--rtol",
        "0.1",
        "--ref-layout",
        trial["ref_layout"].lower(),
        "--cand-layout",
        trial["cand_layout"].lower(),
    ]
    raw = invoke(1, *args, "--json")
    assert not raw.stderr
    expanded = invoke(1, *args, "--json", "--explain")
    assert expanded.stdout == raw.stdout
    assert json.loads(expanded.stderr)["layout_trial"] == trial


@pytest.mark.parametrize("case", ["color", "height", "missing", "nan", "type", "wrong-source"])
def test_layout_trial_requires_supported_and_trusted_inputs(tmp_path, case):
    p, _ = cross(tmp_path)
    rc = 1
    if case == "color":
        p.item("r")["stages"]["model_input"]["channels"] = "BGR"
    if case == "height":
        p.put("c", "model_input", p.tensor()[:, :, :-1])
    if case == "missing":
        rc = 2
        del p.item("c")["stages"]["model_input"]
    if case == "nan":
        p.put("c", "model_input", p.tensor(np.nan))
    if case == "type":
        p.put("c", "model_input", p.tensor(1).astype("u1"))
    if case == "wrong-source":
        rc = 2
        p.item("c")["source_sha256"] = "0" * 64
    stage = audit(p, rc)
    assert stage["metrics"] is None
    assert "layout_trial" not in load(p.out / "explain.json")["cases"][0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("diagnostic_only", False),
        ("ref_layout", "NCHW"),
        ("wh", [4, 5]),
        ("max_abs", 0),
        ("first_over_xyc", [5, 3, 2]),
        ("max_at_xyc", [1, 2, 2]),
        ("different_pixels", 2),
        ("status", "EXACT"),
        ("extra", 0),
    ],
)
def test_impossible_layout_trial_cannot_be_relinked(tmp_path, field, value):
    p, _ = cross(tmp_path, delta=0.5)
    audit(p, 1)
    doc = load(p.out / "explain.json")
    row = doc["cases"][0]["layout_trial"]
    row[field] = value
    index = load(p.out / "review.json")
    index["cases"][0]["explain"]["layout_trial"] = row
    digest = write(p.out / "explain.json", doc)
    index["explain_sha256"] = digest
    evidence = load(p.out / "evidence.json")
    evidence["current"]["explain_sha256"] = digest
    index["evidence_sha256"] = write(p.out / "evidence.json", evidence)
    write(p.out / "review.json", index)
    assert b"EXPLAIN_MISMATCH" in invoke(2, "inspect", p.out).stderr
