"""Q7/Q8: public entry points, publication failures, provenance and redaction."""

import json
import os
import shlex
import subprocess
import sys

import pytest
from test_live import LOCAL, prepare, producer, script
from test_protocol import BIN, Pair, invoke, load, sha, validate
from v55_contract import FILES, FRESH, HISTORY, SECRET, answer, sample, save_prior

BUILD = dict(LOCAL, PIXELAUDIT_REQUIRE_BUILD="1")


def live(a, b):
    return (
        "pair",
        "--images",
        "pictures",
        "--width",
        5,
        "--height",
        4,
        "--full",
        "--ref-program",
        a,
        "--cand-program",
        b,
    )


@pytest.mark.parametrize("command", ["compare", "recheck", "pair", "inspect"])
@pytest.mark.parametrize("flag", ["--answer=4", "--answer=", "--answer=" + SECRET])
def test_unknown_version_is_explicit_and_does_not_echo_user_input(tmp_path, command, flag):
    err = answer(tmp_path, 2, command, error=True, flag=flag)
    assert err["command"] == command
    assert "UNSUPPORTED_VERSION" in err["error"].values()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ("compare", *FILES, "--json"),
        ("compare", *FILES, "--handoff"),
        ("compare", *FILES, "--agent"),
        ("compare", *FILES, "--answer"),
        ("compare", *FILES, "--answer=2"),
        ("compare", *FILES, "--preview", "local"),
        ("recheck", *FILES, "--previous", "old", "--previous-run", "prior"),
        ("pair", "--preview", "local"),
        ("inspect", "audit", "--agent"),
        ("inspect", "audit", "--sample", "2", "--all"),
        ("inspect", "audit", "--after", "2", "--sample", "2"),
    ],
)
def test_parser_conflicts_are_single_redacted_errors(tmp_path, args):
    Pair(tmp_path).prepare()
    err = answer(tmp_path, 2, *args, error=True)
    assert err["command"] == args[0] and "INVALID_ARGUMENT" in err["error"].values()
    assert not (tmp_path / "audit").exists()


def test_version_selection_does_not_eat_a_positional_argument(tmp_path):
    Pair(tmp_path).prepare()
    old = invoke(0, "compare", *FILES, "--answer", "-o", "one", cwd=tmp_path, env=LOCAL)
    newer = answer(tmp_path, 0, "compare", *FILES)
    doc = json.loads(old.stdout)
    validate("answer", doc)
    assert doc["format"] == "pixelaudit.answer/1" and "focus" not in doc
    assert newer["summary"] == doc["summary"]
    assert newer["report_sha256"] == doc["report_sha256"]
    p = invoke(0, "inspect", "--answer=2", "audit", cwd=tmp_path, env=LOCAL)
    assert json.loads(p.stdout)["read_status"] == "OK"
    # After '--' this is positional data, never a request for JSON output.
    p = invoke(2, "compare", "--", "--answer=2", cwd=tmp_path, env=LOCAL)
    assert not p.stdout


def test_regular_html_archive_can_be_inspected_from_a_new_working_directory(tmp_path):
    p = Pair(tmp_path)
    p.item()["stages"]["model_input"]["channels"] = "BGR"
    save_prior(p)
    p.item()["stages"]["model_input"]["channels"] = "RGB"
    p.prepare()
    short = answer(tmp_path, 0, *FRESH)
    dest = tmp_path / ("-离线 引号'$() " + SECRET)
    invoke(0, *FRESH, "-o", dest, cwd=tmp_path, env=LOCAL)
    assert (dest / "index.html").is_file()
    elsewhere = tmp_path / "reader"
    elsewhere.mkdir()
    checked = answer(
        elsewhere,
        0,
        "inspect",
        dest,
        "--previous",
        dest / "previous.json",
        "--expect",
        sha((dest / "review.json").read_bytes()),
    )
    assert checked["focus"]["items"] == short["focus"]["items"]
    assert checked["summary"] == short["summary"] and checked["checks"]["history"] == "RECOMPUTED"


@pytest.mark.parametrize("condition", ["malformed", "existing", "readonly"])
def test_failed_comparison_never_overwrites_or_partially_publishes(tmp_path, condition):
    p = Pair(tmp_path)
    dest = tmp_path / (SECRET + "folder")
    reason = "INPUT_READ"
    if condition == "malformed":
        p.runs["c"]["producer"]["settings"] = ["backend=</script><img>" + SECRET]
    elif condition == "existing":
        dest.mkdir()
        (dest / "marker").write_text("keep")
        reason = "OUTPUT_EXISTS"
    else:
        if os.geteuid() == 0:
            pytest.skip("A privileged process can bypass read-only mode bits")
        folder = tmp_path / "readonly"
        folder.mkdir()
        folder.chmod(0o555)
        dest = folder / dest.name
        reason = "OUTPUT_WRITE"
    p.prepare()
    try:
        err = answer(tmp_path, 2, "compare", *FILES, output=dest, error=True)
        assert err["error"]["reason"] == reason
        if condition == "existing":
            assert (
                list(dest.iterdir()) == [dest / "marker"]
                and (dest / "marker").read_text() == "keep"
            )
        else:
            assert not dest.exists()
        assert not list(tmp_path.rglob(".pixelaudit-*"))
    finally:
        if condition == "readonly":
            folder.chmod(0o755)


def test_mid_write_failure_returns_one_error_and_discards_staging(tmp_path):
    # The child inherits a small regular-file limit. Its stdout and stderr are pipes.
    Pair(tmp_path).prepare()
    setup = """
import os, resource, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (512, 512))
os.execv(sys.argv[1], sys.argv[1:])
"""
    p = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            setup,
            BIN,
            "compare",
            *FILES,
            "--answer=2",
            "-o",
            SECRET + "out",
        ],
        capture_output=True,
        cwd=tmp_path,
        env=LOCAL,
        timeout=15,
    )
    assert p.returncode == 2 and p.stdout.count(b"\n") == 1
    assert (
        SECRET.encode() not in p.stdout + p.stderr
        and str(tmp_path).encode() not in p.stdout + p.stderr
    )
    failed = json.loads(p.stdout)
    validate("answer-v2", failed)
    assert failed["status"] == "ERROR" and failed["error"]["reason"] == "OUTPUT_WRITE"
    assert not (tmp_path / (SECRET + "out")).exists() and not list(tmp_path.glob(".pixelaudit-*"))


def test_batch_error_keeps_private_ids_and_malformed_file_paths_off_stdout(tmp_path):
    p = Pair(tmp_path, [SECRET.ljust(64, "X")])
    p.runs["c"]["run_id"] = SECRET + "id"
    p.runs["c"]["producer"]["entry"] = SECRET + "entry"
    p.runs["c"]["producer"]["libraries"] = ["opencv=" + SECRET + "version"]
    p.item()["stages"]["decoded"]["file"] = "data/" + SECRET + "<script>.npy"
    p.prepare()
    doc = answer(tmp_path, 2, "compare", *FILES)
    assert doc["summary"]["incomplete"] == 1
    assert (
        doc["checks"]["build"] == "NOT_VERIFIED"
        and doc["checks"]["within_side_continuity"] == "NOT_CHECKED"
    )
    assert doc["checks"]["current"] == "RECORDS_READ"
    assert sample(tmp_path, 2) == doc["focus"]["items"][0]
    # Local source lookup is private and must retain real IDs for verification.
    assert load(tmp_path / "audit/evidence.json")["cases"][0]["id"] == p.ids[0]


@pytest.mark.parametrize("operation", ["compare", "recheck", "inspect", "pair"])
def test_build_gate_precedes_any_capture_or_read_only_claim(tmp_path, operation):
    p = Pair(tmp_path)
    save_prior(p)
    p.prepare()
    answer(tmp_path, 0, *FRESH)
    prepare(tmp_path)
    marker = tmp_path / "launched"
    never = script(tmp_path, SECRET + "never", "touch " + shlex.quote(str(marker)))
    choices = {
        "compare": ("compare", *FILES),
        "recheck": FRESH,
        "inspect": ("inspect", "audit", *HISTORY),
        "pair": live(never, never),
    }
    err = answer(tmp_path, 2, *choices[operation], env=BUILD, output="blocked", error=True)
    assert "BUILD_REQUIRED" in err["error"].values()
    assert not marker.exists() and not (tmp_path / "blocked").exists()


def test_actual_pair_keeps_source_receipts_and_does_not_attest_deployment(tmp_path):
    prepare(tmp_path)
    a = producer(tmp_path, SECRET + "left")
    b = producer(tmp_path, SECRET + "right", "x[:,::-1]")
    doc = answer(tmp_path, 1, *live(a, b))
    assert doc["checks"]["current"] == "LIVE_PAIR"
    assert doc["checks"]["build"] == "NOT_VERIFIED"
    folder = tmp_path / "audit"
    current = load(folder / "report/evidence.json")["current"]
    for side, path in [("ref", a), ("cand", b)]:
        source = current["sources"][side]
        assert source["capture_sha256"] == sha((folder / side / "capture.json").read_bytes())
        assert source["program_sha256"] == sha(path.read_bytes())
    row = sample(tmp_path, 1, 1, "--expect", doc["review_sha256"], directory="audit/report")
    assert doc["focus"]["items"] == [row]
    assert row["current"]["model_input"]["nonzero_elements"] == 40


@pytest.mark.parametrize("reason", ["OUTPUT_EXISTS", "CAPTURE_FAILED", "CAPTURE_TIMEOUT"])
def test_capture_failure_and_outer_commit_race_cannot_announce_success(tmp_path, reason):
    prepare(tmp_path)
    normal = producer(tmp_path, SECRET + "normal")
    output = tmp_path / "audit"
    body = 'echo "' + SECRET + 'child"; echo "' + SECRET + 'err" >&2\n'
    if reason == "OUTPUT_EXISTS":
        body += "mkdir " + shlex.quote(str(output)) + "\nexec " + shlex.quote(str(normal))
    else:
        body += "sleep 5" if reason == "CAPTURE_TIMEOUT" else "exit 33"
    broken = script(tmp_path, SECRET + "broken", body)
    opts = ("--timeout", 1) if reason == "CAPTURE_TIMEOUT" else ()
    err = answer(tmp_path, 2, *live(normal, broken), *opts, error=True)
    assert err["error"]["reason"] == reason
    if reason == "OUTPUT_EXISTS":
        assert output.is_dir() and not list(output.iterdir())
    else:
        assert err["error"]["side"] == "cand" and not output.exists()
    assert not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize("mode", [(), ("--json",), ("--agent",), ("--answer",), ("--answer=2",)])
def test_incompatible_report_explains_both_recovery_routes(tmp_path, mode):
    p = Pair(tmp_path)
    p.prepare()
    answer(tmp_path, 0, "compare", *FILES, output="old")
    old = load(tmp_path / "old/report.json")
    old["engine_version"] = "0.1.0-alpha.5.4"
    (tmp_path / "incompatible.json").write_text(json.dumps(old))
    p.runs["c"]["run_id"] = "fixed"
    p.prepare()
    result = invoke(
        2,
        "recheck",
        "--previous",
        "incompatible.json",
        *FILES,
        *mode,
        "-o",
        "after",
        cwd=tmp_path,
        env=LOCAL,
    )
    assert not (tmp_path / "after").exists()
    detail = (
        result.stderr.decode()
        if not mode or mode == ("--json",)
        else json.loads(result.stdout)["next_step"]
    )
    assert all(word in detail for word in ("可信", "旧版", "只读", "重建"))
