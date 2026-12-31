"""First-use contracts. Real commands, offline bundles, unchanged machine replies."""

import json
import re
import shutil

import numpy as np
import pytest
from test_protocol import ROOT, Pair, invoke, load, sha


def entries(root):
    for name in ("ref.npy", "cand.npy"):
        shutil.copyfile(ROOT / "examples/start" / name, root / name)
    return ("diff", "ref.npy", "cand.npy")


@pytest.mark.parametrize("language", ["zh", "en"])
def test_three_entry_points_and_safe_recovery(tmp_path, language):
    lang = ("--lang", language)
    help_page = invoke(0, *lang, "--help").stdout.decode()
    commands = [
        "demo --preview local -o demo",
        "diff ref.npy cand.npy --explain -o input.html",
        "compare --batch records -o audit",
    ]
    assert all(cmd in help_page for cmd in commands)
    assert "--answer" not in help_page and "--agent" not in help_page
    assert ("Choose" if language == "en" else "选择") in help_page
    demo = ("demo", "--preview", "local", "-o", "demo")
    log = invoke(0, *demo, *lang, cwd=tmp_path)
    assert not log.stdout and "DIFF / 1" in log.stderr.decode()
    assert "y=499" in log.stderr.decode() and "640" in log.stderr.decode()
    assert (tmp_path / "demo/index.html").is_file()
    invoke(2, *demo, *lang, cwd=tmp_path)
    for subcommand in ("demo", "diff", "compare"):
        text = invoke(0, subcommand, "--help", *lang).stdout.decode()
        assert "--preview" in text and "--lang" in text
    diff = entries(tmp_path)
    missing = invoke(2, *lang, "diff", "ref.npy", "bad.npy", cwd=tmp_path)
    assert not missing.stdout
    assert ("Candidate" if language == "en" else "候选") in missing.stderr.decode()
    args = (*lang, *diff, "--explain", "-o", "input.html")
    first = invoke(1, *args, cwd=tmp_path)
    assert not first.stdout
    assert ("over tolerance" if language == "en" else "超差") in first.stderr.decode()
    saved = sha((tmp_path / "input.html").read_bytes())
    conflict = invoke(2, *args, cwd=tmp_path)
    assert "input-new.html" in conflict.stderr.decode()
    assert sha((tmp_path / "input.html").read_bytes()) == saved
    invoke(1, *args[:-1], "input-new.html", cwd=tmp_path)
    invoke(0, *lang, "diff", "ref.npy", "ref.npy", cwd=tmp_path)
    (tmp_path / "demo/records").rename(tmp_path / "records")
    batch = (*lang, "compare", "--batch", "records", "-o", "audit")
    result = invoke(1, *batch, cwd=tmp_path)
    assert not result.stdout and "audit/index.html" in result.stderr.decode()
    assert (tmp_path / "audit/index.html").is_file()
    raw = load(tmp_path / "audit/report.json")
    assert raw["scope"] == "synthetic" and raw["originals"]["cases"][0]["suite_match"]
    measures = raw["cases"][0]["stages"]["model_input"]["metrics"]
    assert measures["different_pixels"] == 640 and measures["max_at_xyc"] == [320, 499, 0]
    invoke(2, *batch, cwd=tmp_path)
    invoke(1, "inspect", "audit", "--summary", cwd=tmp_path)


BATCH = ["compare", "--ref", "r", "--cand", "c", "--suite", "suite.json", "--policy", "policy.json"]


@pytest.mark.parametrize(
    "left,right,exit_code,zh,en,pixels",
    [
        (-2, -2, 1, "双侧超出 [0,1]", "Both sides outside [0,1]", 0),
        (0.25, 0.26, 0, "数值不同，在容差内", "Different, within tolerance", 0),
        (0.25, 1.25, 1, "候选端超出 [0,1]", "Candidate outside [0,1]", 20),
        (0.25, None, 2, "候选端缺证", "Candidate evidence missing", None),
        (0.25, np.inf, 1, "候选端含非有限值", "Nonfinite candidate", None),
        (np.nan, 0, 1, "参考端含非有限值", "Nonfinite reference", None),
        (0.5, 0.5, 0, "数值完全相同", "Exactly equal", 0),
    ],
)
def test_values_rules_and_coverage_are_separate(tmp_path, left, right, exit_code, zh, en, pixels):
    pair = Pair(tmp_path)
    pair.policy.update(mode="input", atol=0.02)
    pair.put("r", "model_input", pair.tensor(left))
    if right is None:
        del pair.item()["stages"]["model_input"]
    else:
        pair.put("c", "model_input", pair.tensor(right))
    pair.prepare()
    for lang, needle in (("zh", zh), ("en", en)):
        proc = invoke(exit_code, *BATCH, "-o", lang, "--lang", lang, cwd=tmp_path)
        terminal = proc.stderr.decode()
        assert not proc.stdout and needle in terminal
        page = (tmp_path / lang / "index.html").read_text()
        static = re.search(r"<noscript>(.*?)</noscript>", page, re.S)[1]
        assert needle in static and ("PASS / 0", "DIFF / 1", "INCOMPLETE / 2")[exit_code] in static
        assert ("超差像素 " + ("未知" if pixels is None else str(pixels))) in static
        if right == 0.26:
            assert "完全相同" not in static and "Exactly equal" not in static
        if right == -2:
            assert "数值完全相同" in static and "超差像素 0" in static
    assert (tmp_path / "zh/report.json").read_bytes() == (tmp_path / "en/report.json").read_bytes()


@pytest.mark.parametrize("flag", ["--agent", "--answer=3", "--json"])
def test_language_preserves_array_protocols_and_errors(tmp_path, flag):
    command = entries(tmp_path)
    for args, code in ((command, 1), (command[:2] + ("MissingCanary.npy",), 2)):
        old = invoke(code, *args, flag, cwd=tmp_path)
        for lang in [("en",), ("zh",)]:
            now = invoke(code, "--lang", *lang, *args, flag, cwd=tmp_path)
            assert (now.stdout, now.stderr) == (old.stdout, old.stderr)
    failure = invoke(2, "--lang=en", *command, "--answer=3", "--agent", cwd=tmp_path)
    assert not failure.stderr and json.loads(failure.stdout)["status"] == "ERROR"


@pytest.mark.parametrize(
    "flag",
    ["--answer", "--answer=2", "--answer=3", "--agent", "--json", "--summary", "--handoff"],
)
def test_language_preserves_batch_protocols_and_conflicts(tmp_path, flag):
    Pair(tmp_path).prepare()
    commands = []
    for lang in ("en", "zh", "default"):
        options = ["--lang", lang] if lang != "default" else []
        proc = invoke(0, *BATCH, "-o", lang, flag, *options, cwd=tmp_path)
        if flag == "--handoff":
            assert (tmp_path / lang / "PixelAudit.md").is_file()
            assert proc.stdout == (tmp_path / lang / "PixelAudit.md").read_bytes()
        else:
            assert json.loads(proc.stdout)["status"] == "PASS"
            assert not proc.stderr
        commands.append(proc.stdout)
    assert commands[0] == commands[1] == commands[2]
    second = "--answer=3" if flag in ("--agent", "--json", "--summary", "--handoff") else "--agent"
    invalid = invoke(2, "--lang", "en", *BATCH, "-o", "bad", flag, second, cwd=tmp_path)
    assert not (tmp_path / "bad").exists()
    assert json.loads(invalid.stdout)["status"] == "ERROR"


def test_lang_option_is_not_a_new_protocol_or_a_positional_override(tmp_path):
    diff = entries(tmp_path)
    (tmp_path / "cand.npy").rename(tmp_path / "--lang=en")
    result = invoke(1, "diff", "--", diff[1], "--lang=en", cwd=tmp_path)
    assert "数值超差" in result.stderr.decode() and not result.stdout
    bad = invoke(2, "--lang=unsupported", *diff, "--answer=3", cwd=tmp_path)
    assert json.loads(bad.stdout)["status"] == "ERROR" and not bad.stderr
    assert b"unsupported" not in bad.stdout and b"cand.npy" not in bad.stdout


def test_archive_version_recovery_is_not_a_missing_file(tmp_path):
    Pair(tmp_path).prepare()
    invoke(0, *BATCH, "-o", "original", cwd=tmp_path)
    index = tmp_path / "original/review.json"
    metadata = load(index)
    metadata["engine_version"] = "0.0.0"
    index.write_text(json.dumps(metadata))
    for lang in ("zh", "en"):
        result = invoke(2, "--lang", lang, "inspect", "original", "--all", cwd=tmp_path)
        assert not result.stdout
        message = result.stderr.decode()
        assert "UNSUPPORTED_VERSION" in message and "trusted original CLI" in message
        assert "Restore missing" not in message
        raw = invoke(2, "--lang", lang, "inspect", "original", "--answer=3", cwd=tmp_path)
        assert "UNSUPPORTED_VERSION" in raw.stdout.decode() and not raw.stderr


def test_explicit_focus_selects_the_same_sample_in_terminal_and_fallback(tmp_path):
    pair = Pair(tmp_path, ids=("sample-a", "sample-b"))
    pair.policy.update(mode="input")
    pair.put("c", "model_input", pair.tensor(-2), index=1)
    pair.prepare()
    for focus, word in [("sample-a", "#1"), ("sample-b", "#2")]:
        proc = invoke(
            1, *BATCH, "--preview", "local", "--preview-case", focus, "-o", focus, cwd=tmp_path
        )
        assert word in proc.stderr.decode().splitlines()[0]
        text = (tmp_path / focus / "index.html").read_text()
        assert word in re.search(r"<noscript>(.*?)</noscript>", text, re.S)[1]


@pytest.mark.parametrize("command", ("demo", "compare", "diff"))
def test_first_use_parse_errors_have_a_localized_example(tmp_path, command):
    for lang in ("zh", "en"):
        proc = invoke(2, "--lang", lang, command, cwd=tmp_path)
        text = proc.stderr.decode()
        assert not proc.stdout and f"./pixelaudit {command}" in text
        assert bool(re.search(r"[\u4e00-\u9fff]", text)) == (lang == "zh")
