"""Offline first-use examples. Exercise human and machine paths separately."""

import json
import shutil
import subprocess
import sys

import numpy as np
import pytest
from test_protocol import ROOT, invoke, load, sha
from test_v55_guide import inventory, mixed_batch

START = ROOT / "examples/start"
ENTRIES = ROOT / "examples/start/entries.json"


def inputs(root):
    for name in ("ref.npy", "cand.npy"):
        shutil.copyfile(START / name, root / name)
    return ["diff", "ref.npy", "cand.npy"]


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_start_is_offline_and_shares_the_checked_commands(tmp_path, lang):
    args = ["guide", "start"] + ([] if lang == "zh" else ["--english"])
    p = invoke(0, *args, cwd=tmp_path)
    page = p.stdout.decode()
    assert not p.stderr and not list(tmp_path.iterdir())
    entry = load(ENTRIES)
    assert entry["format"] == "pixelaudit.entry/1"
    assert entry["handoff"][lang] in page
    assert [r["id"] for r in entry["routes"]] == [
        "diff",
        "demo",
        "batch",
        "summary",
        "inspect",
        "recheck",
        "source",
    ]
    for route in entry["routes"]:
        assert route["command"] in page
        for value in route[lang].values():
            assert value in page
    assert "0.2.0" in page and "alpha." not in page


def test_distributable_examples_recreate_without_writes_to_existing_files(tmp_path):
    args = [sys.executable, "-I", "-B", START / "generate.py", "--out", tmp_path]
    subprocess.run(args, check=True, timeout=10)
    before = inventory(tmp_path)
    assert len(before) == 2
    for name in ["ref.npy", "cand.npy"]:
        p = tmp_path / name
        assert p.read_bytes() == (START / name).read_bytes()
        with p.open("rb") as stream:
            assert np.lib.format.read_magic(stream) == (1, 0)
        a = np.load(p, allow_pickle=False)
        assert a.shape == (1, 3, 4, 6) and a.dtype.str == "<f4" and a.flags.c_contiguous
    assert subprocess.run(args, timeout=10, capture_output=True).returncode != 0
    assert before == inventory(tmp_path)
    same = invoke(0, "diff", "ref.npy", "ref.npy", "--answer=3", cwd=tmp_path)
    assert json.loads(same.stdout)["status"] == "PASS"
    x = invoke(1, "diff", "ref.npy", "cand.npy", "--answer=3", cwd=tmp_path)
    d = json.loads(x.stdout)
    assert d["atol"] == d["rtol"] == 0
    assert d["ref"]["sha256"] == sha((tmp_path / "ref.npy").read_bytes())
    assert d["cand"]["sha256"] == sha((tmp_path / "cand.npy").read_bytes())
    m = d["numeric"]
    assert m["over_tolerance_pixels"] == 1 and m["over_tolerance_elements"] == 3
    assert m["first_over_xyc"] == m["max_at_xyc"] == [2, 1, 0] and m["max_abs"] == 0.5


@pytest.mark.parametrize("filename", ["input.html", "含 空格.html", "./-test.html"])
def test_report_only_announced_after_exclusive_publish(tmp_path, filename):
    args = [*inputs(tmp_path), "--explain", "-o", filename]
    p = invoke(1, *args, cwd=tmp_path)
    lines = p.stderr.decode()
    assert filename in lines and "打开" in lines and "比较已完成" in lines and "DIFF" in lines
    assert "参考在前" in lines and "diff cand.npy ref.npy" in lines
    before = inventory(tmp_path)
    again = invoke(2, *args, cwd=tmp_path)
    bad = again.stderr.decode()
    assert "ERROR" in bad and "input-new.html" in bad and "比较已完成" not in bad
    assert before == inventory(tmp_path)
    invoke(1, *args[:-1], "input-new.html", cwd=tmp_path)


def test_machine_output_does_not_inherit_human_recovery(tmp_path):
    command = inputs(tmp_path)
    for flag in ("--agent", "--answer=3", "--json"):
        p = invoke(1, *command, flag, cwd=tmp_path)
        assert not p.stderr and json.loads(p.stdout)["status"] == "DIFF"
        bad = invoke(2, "diff", "PrivateCanary404.npy", "cand.npy", flag, cwd=tmp_path)
        assert "input-new.html" not in bad.stderr.decode()
        if flag != "--json":
            assert b"PrivateCanary404" not in bad.stdout + bad.stderr
            assert bad.stderr == (b"pixelaudit: INPUT_READ\n" if flag == "--agent" else b"")


def test_paths_with_leading_hyphen_and_spaces(tmp_path):
    inputs(tmp_path)
    (tmp_path / "ref.npy").rename(tmp_path / "ref data.npy")
    (tmp_path / "cand.npy").rename(tmp_path / "-cand.npy")
    p = invoke(2, "diff", "ref data.npy", "-cand.npy", cwd=tmp_path)
    assert "./-cand.npy" in p.stderr.decode() and "空格" in p.stderr.decode()
    invoke(
        1,
        "diff",
        "./ref data.npy",
        "./-cand.npy",
        "--explain",
        "-o",
        "input-new.html",
        cwd=tmp_path,
    )


@pytest.mark.parametrize("bad", ["dtype", "ambiguous", "conflict", "missing"])
def test_side_specific_human_recovery(tmp_path, bad):
    inputs(tmp_path)
    path = tmp_path / "bad.npy"
    p = ["diff", "ref.npy", path]
    if bad == "dtype":
        np.save(path, np.zeros((1, 3, 4, 6), dtype="<f2"))
        cue = "NPY 1.0"
    elif bad == "ambiguous":
        np.save(path, np.zeros((1, 3, 4, 3), dtype="<f4"))
        cue = "--cand-layout"
    elif bad == "conflict":
        shutil.copyfile(tmp_path / "cand.npy", path)
        p.extend(["--cand-layout", "nhwc"])
        cue = "--cand-layout"
    else:
        cue = "./"
    err = invoke(2, *p, cwd=tmp_path).stderr.decode()
    assert "ERROR" in err and "候选" in err and cue in err
    assert str(tmp_path) not in err and "比较已完成" not in err


def test_demo_status_does_not_imply_a_passing_comparison(tmp_path):
    p = invoke(0, "demo", "--preview", "local", "-o", "demo", cwd=tmp_path)
    err = p.stderr.decode()
    assert all(word in err for word in ("首例", "差异", "demo/index.html"))
    assert (tmp_path / "demo/index.html").is_file()


def test_recovery_distinguishes_missing_pin_from_incomplete_evidence(tmp_path):
    mixed_batch(tmp_path / "records")
    d = json.loads(
        invoke(2, "compare", "--batch", "records", "--summary", "-o", "audit", cwd=tmp_path).stdout
    )
    assert d["operation_status"] == "OK" and d["status"] == "INCOMPLETE" and d["decision"] == "HOLD"
    p = invoke(2, "inspect", "audit", "--summary", "--sample", "1", cwd=tmp_path)
    err = json.loads(p.stdout)
    assert err["operation_status"] == err["read_status"] == err["status"] == "ERROR"
    assert err["error"]["reason"] == "SAMPLE_PIN_REQUIRED" and not p.stderr
    assert all(
        s in err["next_step"]
        for s in ("inspect audit --summary", "review_sha256", "--expect", "--previous")
    )
