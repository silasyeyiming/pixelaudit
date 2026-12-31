"""A policy is an input. Its range and layout must reach terminals and offline reports."""

import json
import re

import numpy as np
import pytest
from test_first_use import BATCH
from test_policy_inputs import config
from test_policy_layout import cross
from test_protocol import Pair, invoke, load


def page(root):
    raw = (root / "audit/index.html").read_text(encoding="utf-8")
    summary = re.search(r"<noscript>(.*?)</noscript>", raw, re.S)[1]
    (view,) = json.loads(
        re.search(r'<script id="payload" type="application/json">(.*?)</script>', raw, re.S)[1]
    )
    return summary, view


@pytest.mark.parametrize("layout", ["NCHW", "NHWC"])
@pytest.mark.parametrize(
    "right, code, message",
    [
        (-2, 0, "Exactly equal"),
        (-1.85, 0, "Different, within tolerance"),
        (2, 1, "Values over tolerance"),
        (3.25, 1, "Candidate outside [-3,3]"),
        (None, 2, "Candidate evidence missing"),
    ],
)
def test_input_contract_across_first_use_views(tmp_path, right, code, message, layout):
    p = Pair(tmp_path, size=(3, 3))
    config(p, layout)
    for side, value in [("r", -2), ("c", right)]:
        if value is None:
            del p.item(side)["stages"]["model_input"]
        else:
            a = np.full((1, 3, 3, 3), value, dtype="<f4")
            p.put(side, "model_input", a, layout=layout)
    p.prepare()
    result = invoke(code, *BATCH, "-o", "audit", "--preview", "local", "--lang", "en", cwd=tmp_path)
    summary, view = page(tmp_path)
    for text in (result.stderr.decode(), summary):
        assert message in text and f"float32 · {layout} · RGB · [-3,3]" in text
        assert "outside [0,1]" not in text
    embedded = json.loads(view["raw"])
    assert embedded == load(tmp_path / "audit/report.json")
    assert embedded["schema"] == 1 and embedded["policy"]["schema"] == 2
    if right is not None:
        preview = view["preview"]["items"]["s-41/model_input"]["pixels"]
        assert preview["layout"] == layout and preview["dtype"] == "<f4"


@pytest.mark.parametrize("delta", [0, 0.125, 0.5])
def test_trial_in_html_does_not_replace_formal_abi_conflict(tmp_path, delta):
    p, _ = cross(tmp_path, delta=delta)
    p.prepare()
    invoke(1, *BATCH, "-o", "audit", "--explain", "--preview", "local", cwd=tmp_path)
    summary, view = page(tmp_path)
    assert "DIFF / 1" in summary and "ABI" in summary and "Pixels over tolerance unknown" in summary
    row = json.loads(view["raw"])["cases"][0]["stages"]["model_input"]
    assert row["metrics"] is None
    assert "s-41/model_input" not in view["preview"]["items"]
    trial = view["explain"]["cases"][0]["layout_trial"]
    assert trial["diagnostic_only"] and trial["max_abs"] == delta
    assert trial == load(tmp_path / "audit/review.json")["cases"][0]["explain"]["layout_trial"]
