"""Check the real synthetic demo against a normal comparison of the same records."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

CLI = Path(
    os.getenv("PIXELAUDIT_BIN", Path(__file__).resolve().parents[1] / "target/release/pixelaudit")
).resolve()


def payload(path):
    text = path.read_text()
    raw = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text, re.S)
    return json.loads(raw[1])


@pytest.mark.parametrize("local", [False, True])
def test_demo_handoff_preserves_first_conflict_and_preview_consent(tmp_path, local):
    preview = ["--preview", "local"] if local else []
    demo = subprocess.run(
        [CLI, "demo", *preview, "-o", "demo"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert (demo.returncode, demo.stdout) == (0, "")
    page = tmp_path / "demo/index.html"
    views = payload(page)
    assert len(views) == 5
    assert [json.loads(v["raw"])["exit_code"] for v in views] == [1, 1, 0, 2, 2]
    pair = tmp_path / "demo/evidence"
    single = subprocess.run(
        [
            CLI,
            "compare",
            "--suite",
            pair / "suite.json",
            "--policy",
            pair / "full.json",
            "--ref",
            pair / "A",
            "--cand",
            pair / "B",
            *preview,
            "-o",
            "single",
        ],
        cwd=tmp_path,
        capture_output=True,
        timeout=40,
    )
    assert single.returncode == 1
    (normal,) = payload(tmp_path / "single/index.html")
    for item in (views[0], normal):
        c = json.loads(item["raw"])["cases"][0]
        assert c["first_diff"] == "resized"
        assert c["stages"]["resized"]["metrics"] is None
        assert c["stages"]["letterbox"]["metrics"]["max_at_xyc"] == [320, 499, 2]
        assert c["stages"]["model_input"]["metrics"]["max_at_xyc"] == [320, 499, 0]
        assert item["preview"]["local"] is local
        items = item["preview"]["items"]
        assert any("data" in (x.get("pixels") or {}) for x in items.values()) is local
    assert all(t in demo.stderr for t in ["demo/index.html", "首例", "差异", "DIFF", "1"]), (
        demo.stderr
    )
