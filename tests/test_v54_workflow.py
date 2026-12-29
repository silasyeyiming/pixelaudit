"""Real executable and directories. Never simulate a committed result in a stub."""

import json
import os
import shutil
import subprocess

import pytest
from test_live import LOCAL, ci, prepare, producer, script
from test_protocol import BIN, Pair, invoke, load, sha, write


def machine(root, rc, *args, env=LOCAL):
    result = invoke(rc, *args, "--answer", cwd=root, env=env)
    assert result.stdout.count(b"\n") == 1
    answer = json.loads(result.stdout)
    assert answer["format"] == "pixelaudit.answer/1"
    assert answer["command"] == args[0]
    assert answer["exit_code"] == rc
    assert str(root).encode() not in result.stdout
    return answer


def live(a, b):
    return [
        "pair",
        "--ref-program",
        a,
        "--cand-program",
        b,
        "--images",
        "pictures",
        "--width",
        "5",
        "--height",
        "4",
        "--full",
        "-o",
        "out",
    ]


def test_pair_requires_build_before_running_any_producer(tmp_path):
    prepare(tmp_path)
    a = script(tmp_path, "unreached", f"touch '{tmp_path}/launched'")
    answer = machine(tmp_path, 2, *live(a, a), env=dict(LOCAL, PIXELAUDIT_REQUIRE_BUILD="1"))
    assert answer["status"] == "ERROR" and answer["error"]["reason"] == "BUILD_REQUIRED"
    assert not (tmp_path / "launched").exists() and not (tmp_path / "out").exists()
    invoke(2, *live(a, a), cwd=tmp_path, env=dict(LOCAL, PIXELAUDIT_REQUIRE_BUILD="1"))
    assert not (tmp_path / "launched").exists()


@pytest.mark.parametrize("human", [True, False])
def test_pair_raced_outer_publication_cannot_print_success(tmp_path, human):
    prepare(tmp_path)
    a = producer(tmp_path, "first")
    b = script(tmp_path, "second", f"mkdir '{tmp_path}/out'\nexec '{a}'")
    if human:
        p = invoke(2, *live(a, b), cwd=tmp_path, env=LOCAL)
        assert not p.stdout and b"PASS" not in p.stderr and b"report.json" not in p.stderr
    else:
        answer = machine(tmp_path, 2, *live(a, b))
        assert answer["status"] == "ERROR"
        assert answer["error"]["reason"] == "OUTPUT_EXISTS"
        assert not {"summary", "report_sha256", "changes", "review_sha256"} & answer.keys()
    assert (tmp_path / "out").is_dir() and not list((tmp_path / "out").iterdir())
    assert not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize("side,timeout", [("ref", False), ("cand", False), ("cand", True)])
def test_pair_capture_failure_is_not_a_comparison(tmp_path, side, timeout):
    prepare(tmp_path)
    good = producer(tmp_path, "ready")
    bad = script(
        tmp_path,
        "broken",
        "echo 'do-not-print-secret'; echo 'do-not-print-secret' >&2\n"
        + ("sleep 6" if timeout else "exit 27"),
    )
    inputs = (bad, good) if side == "ref" else (good, bad)
    args = [*live(*inputs), "--answer"] + (["--timeout", "1"] if timeout else [])
    raw = invoke(2, *args, cwd=tmp_path, env=LOCAL)
    assert b"do-not-print-secret" not in raw.stdout + raw.stderr
    answer = json.loads(raw.stdout)
    assert answer["status"] == "ERROR"
    assert answer["error"]["side"] == side
    assert answer["error"]["reason"] == ("CAPTURE_TIMEOUT" if timeout else "CAPTURE_FAILED")
    assert not (tmp_path / "out").exists()


def test_pair_complete_has_live_binding_but_no_build_claim(tmp_path):
    prepare(tmp_path)
    a = producer(tmp_path, "first")
    d = machine(tmp_path, 0, *live(a, a))
    assert d["status"] == "PASS"
    report = tmp_path / "out/report"
    assert sha((report / "report.json").read_bytes()) == d["report_sha256"]
    assert not (report / "index.html").exists()
    data = load(report / "evidence.json")
    assert data["current"]["mode"] == "LIVE_PAIR"
    assert data["build_verified"] is False
    for side in ("ref", "cand"):
        capture = tmp_path / "out" / side / "capture.json"
        assert data["current"]["sources"][side]["capture_sha256"] == sha(capture.read_bytes())
        assert load(capture)["identity"]["program_sha256"] == sha(a.read_bytes())
    assert d["evidence_sha256"] == sha((report / "evidence.json").read_bytes())


def cards(root):
    p = Pair(root, ["z", "a", "b"])
    p.put("c", "model_input", p.tensor(0.5), index=1)
    p.prepare()
    shutil.copytree(root / "c", root / "previous")
    p.put("c", "model_input", p.tensor(), index=1)
    p.runs["c"]["run_id"] = "after"
    p.runs["c"]["cases"].reverse()
    p.prepare()
    return ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]


def test_previous_run_same_as_two_step_and_id_positions(tmp_path):
    args = cards(tmp_path)
    d = machine(tmp_path, 0, "recheck", "--previous-run", "previous", *args, "-o", "one")
    assert d["changes"]["resolved"]["samples"] == [1]
    assert d["changes"]["unchanged"]["samples"] == [2, 3]
    invoke(
        1, "compare", *args[:-1], "previous", "--explain", "--no-html", "-o", "old", cwd=tmp_path
    )
    old = tmp_path / "old/report.json"
    two = machine(tmp_path, 0, "recheck", "--previous", old, *args, "-o", "two")
    assert d["changes"] == two["changes"]
    for name in (
        "report.json",
        "changes.json",
        "attachments.json",
        "explain.json",
        "previous.json",
    ):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    for name in ("report.json", "attachments.json", "explain.json"):
        mapped = "previous.json" if name == "report.json" else "previous-" + name
        assert (tmp_path / "old" / name).read_bytes() == (tmp_path / "one" / mapped).read_bytes()
    for output in ("one", "two"):
        r = tmp_path / output
        data = load(r / "evidence.json")
        assert [row["sample"] for row in data["cases"]] == [1, 2, 3]
        assert [row["ref"] for row in data["cases"]] == [1, 2, 0]
        assert [row["cand"] for row in data["cases"]] == [1, 0, 2]
        assert [row["previous"] for row in data["cases"]] == (
            [1, 2, 0] if output == "one" else [None] * 3
        )
        assert data["history"]["mode"] == ("RECOMPUTED" if output == "one" else "REPORT_ONLY")
        pin = sha((r / "review.json").read_bytes())
        q = invoke(
            0, "inspect", r, "--previous", r / "previous.json", "--expect", pin, "--agent", "--all"
        )
        assert json.loads(q.stdout)["history"] == "VERIFIED"


def test_invalid_history_before_full_comparison(tmp_path):
    args = cards(tmp_path)
    (tmp_path / "c/run.json").write_bytes(b"not a manifest")
    p = invoke(2, "recheck", "--previous", "missing", "--answer", *args, "-o", "out", cwd=tmp_path)
    assert json.loads(p.stdout)["error"]["reason"] == "BASELINE_CHANGED"
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "fault", ["missing", "same", "producer", "entry", "ci", "wrong-suite", "malformed"]
)
def test_recheck_fails_closed(tmp_path, fault):
    args = cards(tmp_path)
    before = tmp_path / "previous"
    pair = load(before / "run.json")
    if fault == "missing":
        (before / pair["cases"][0]["stages"]["decoded"]["file"]).unlink()
    if fault == "same":
        pair["run_id"] = "after"
    if fault == "producer":
        pair["producer"]["name"] = "other"
    if fault == "entry":
        pair["producer"]["entry"] = "other"
    if fault == "ci":
        pair["run_id"] = "ci-live-" + "b" * 56
    if fault == "wrong-suite":
        pair["suite_sha256"] = "e" * 64
    write(before / "run.json", pair)
    if fault == "malformed":
        (before / "run.json").write_text("[]")
    d = machine(tmp_path, 2, "recheck", *args, "--previous-run", before, "-o", "out")
    assert d["status"] == "ERROR" and not d.get("changes")
    assert not (tmp_path / "out").exists()


def test_previous_conflicts_and_flag_termination(tmp_path):
    args = cards(tmp_path)
    d = machine(
        tmp_path,
        2,
        "recheck",
        "--previous",
        "old",
        "--previous-run",
        "previous",
        *args,
        "-o",
        "out",
    )
    assert d["error"]["reason"] == "INVALID_ARGUMENT"
    p = subprocess.run(
        [BIN, "compare", "--", "--answer"], capture_output=True, env=os.environ, check=False
    )
    assert p.returncode == 2 and not p.stdout


@pytest.mark.parametrize("scenario", ["missing", "wrong-job", "missing-build", "ref-changed"])
def test_ci_history_wrong_before_producer_starts(tmp_path, scenario):
    images = prepare(tmp_path)
    good = producer(tmp_path, "good")
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--program",
        good,
        "-o",
        "ref",
        cwd=tmp_path,
        env=LOCAL,
    )
    if scenario != "missing":
        ci(tmp_path, 0, good, "before")
    if scenario == "missing-build":
        (tmp_path / "before/build.json").unlink()
    if scenario == "ref-changed":
        path = tmp_path / "ref/run.json"
        path.write_bytes(path.read_bytes() + b" ")
    job = "219.2.before" if scenario == "wrong-job" else "219.2.after"
    sentinel = script(tmp_path, "sentinel", 'touch "$PWD/unexpected"; exit 88')
    err = ci(tmp_path, 2, sentinel, "after", job=job, prev="before")
    assert b"BASELINE_CHANGED" in err
    assert not (tmp_path / "unexpected").exists()


def test_partial_answer_archive_requires_all_bound_files(tmp_path):
    args = cards(tmp_path)
    machine(tmp_path, 0, "recheck", "--previous-run", "previous", *args, "-o", "out")
    d = tmp_path / "out"
    before = load(d / "review.json")
    for name in (
        "previous.json",
        "previous-explain.json",
        "previous-attachments.json",
        "evidence.json",
    ):
        f = d / name
        raw = f.read_bytes()
        f.write_bytes(raw + b" ")
        answer = json.loads(invoke(2, "inspect", d, "--all", "--agent").stdout)
        assert answer["read_status"] == "ERROR"
        f.write_bytes(raw)
    before.pop("evidence_sha256")
    write(d / "review.json", before)
    assert (
        json.loads(invoke(2, "inspect", d, "--agent").stdout)["error"]["code"]
        == "EVIDENCE_MISMATCH"
    )


def test_previous_run_invalid_focus_takes_precedence(tmp_path):
    args = cards(tmp_path)
    (tmp_path / "previous/run.json").write_bytes(b"{")
    q = invoke(
        2,
        "recheck",
        "--previous-run",
        "previous",
        *args,
        "--agent",
        "--sample",
        "4",
        "-o",
        "out",
        cwd=tmp_path,
    )
    assert b"INVALID_ARGUMENT" in q.stdout
    assert not (tmp_path / "out").exists()


def test_pair_human_displays_capture_and_html_legacy_projection(tmp_path):
    prepare(tmp_path)
    a = producer(tmp_path, "good")
    p = invoke(0, *live(a, a), cwd=tmp_path, env=LOCAL)
    assert "按套件核对 PNG 内容" in p.stderr.decode()
    html = (tmp_path / "out/report/index.html").read_bytes()
    [payload] = json.loads(
        html.split(b'id="payload" type="application/json">')[1].split(b"</script>")[0]
    )
    assert payload["live"] is True and payload["agent"]["command"] == "compare"
