"""Black-box comparison of process status, business status, files and channels."""

import json
import shutil
import subprocess

import jsonschema
import numpy as np
import pytest
from test_live import ENV, LOCAL, REV, prepare, producer
from test_protocol import BIN, Pair, invoke, load, sha, validate, write

PRIVATE = "不外发 （含空格） PRIVATE_GATE_612"
INPUTS = ("--ref", "r", "--cand", "c", "--policy", "policy.json", "--suite", "suite.json")


def run(root, *args, env=LOCAL):
    return subprocess.run(
        [BIN, *map(str, args)], cwd=root, env=env, capture_output=True, timeout=30
    )


def machine(p, command, status, code, *, failure=None):
    assert p.returncode == code
    assert not p.stderr
    assert p.stdout.count(b"\n") == 1
    assert PRIVATE.encode() not in p.stdout
    value = json.loads(p.stdout)
    assert value["format"] == "pixelaudit.answer/3"
    validate("answer-v3", value)
    assert value["command"] == command
    assert value["exit_code"] == code
    assert value["status"] == status
    assert value["operation_status"] == ("ERROR" if failure else "OK")
    if failure:
        reason, target = failure
        assert value["decision"] == "HOLD"
        assert value["checks"]["build"] == "NOT_VERIFIED"
        assert value["error"]["can_continue"] is False
        assert value["error"]["reason"] == reason
        assert value["error"]["object"] == target
        assert value["error"]["code"] and value["next_step"]
        assert "summary" not in value
    return value


def failed(p, command, reason, target):
    return machine(p, command, "ERROR", 2, failure=(reason, target))


@pytest.mark.parametrize(
    ("cause", "target"),
    [
        ("REFERENCE_CHANGED", "--ref"),
        ("POLICY_CHANGED", "--policy"),
        ("ENGINE_CHANGED", "--previous"),
        ("PREVIOUS_MISSING", "--previous"),
        ("PREVIOUS_INCOMPLETE", "--previous"),
        ("CANDIDATE_REUSED", "--cand"),
        ("PRODUCER_CHANGED", "--cand"),
        ("SUITE_CHANGED", "--suite"),
        ("PREVIOUS_INVALID", "--previous"),
    ],
)
def test_history_error_is_actionable_without_rewriting_history(tmp_path, cause, target):
    root = tmp_path / PRIVATE
    p = Pair(root)
    if cause == "PREVIOUS_INCOMPLETE":
        p.item()["stages"].pop("model_input")
    p.check(2 if cause == "PREVIOUS_INCOMPLETE" else 0)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "c" if cause == "CANDIDATE_REUSED" else "revision2"
    p.put("c", "model_input", p.tensor())
    if cause == "REFERENCE_CHANGED":
        p.runs["r"]["run_id"] = "reference2"
    if cause == "POLICY_CHANGED":
        p.policy["atol"] = 0
    if cause == "ENGINE_CHANGED":
        copy = load(old)
        copy["engine_version"] = "0.1.0-alpha.1"
        old = root / "older.json"
        write(old, copy)
    if cause == "PREVIOUS_MISSING":
        old = root / f"{PRIVATE}.json"
    if cause == "PRODUCER_CHANGED":
        p.runs["c"]["producer"]["entry"] = "classify"
    if cause == "SUITE_CHANGED":
        p.suite["suite_id"] = "other"
    if cause == "PREVIOUS_INVALID":
        old = root / "malformed.json"
        old.write_bytes(b"{")
    p.prepare()
    pin = old.read_bytes() if old.exists() else None
    args = ("recheck", *INPUTS, "--previous", old, "-o", "blocked")
    legacy = run(root, *args, "--answer=2")
    assert legacy.returncode == 2 and not legacy.stderr
    assert json.loads(legacy.stdout)["error"]["reason"] == "BASELINE_CHANGED"
    result = failed(run(root, *args, "--answer=3"), "recheck", cause, target)
    assert result["error"]["code"] == "BASELINE_CHANGED"
    assert not (root / "blocked").exists()
    assert (old.read_bytes() if old.exists() else None) == pin
    assert not list(root.glob(".pixelaudit-*"))
    # Only current facts can be obtained by starting a separate, fresh comparison.
    current = run(root, "compare", *INPUTS, "-o", "current", "--answer=3")
    assert machine(current, "compare", "PASS", 0)["checks"]["history"] == "NONE"


@pytest.mark.parametrize(("rc", "status"), [(1, "DIFF"), (2, "INCOMPLETE")])
def test_business_exits_are_readable_and_collisions_are_not(tmp_path, rc, status):
    p = Pair(tmp_path)
    if rc == 1:
        p.put("c", "model_input", p.tensor(0.125))
    else:
        p.item()["stages"].pop("model_input")
    p.prepare()
    dest = tmp_path / f"-{PRIVATE}"
    args = ("compare", *INPUTS, "-o", f"./{dest.name}")
    answer = machine(run(tmp_path, *args, "--answer=3"), "compare", status, rc)
    assert answer["decision"] == "HOLD"
    assert answer["review_sha256"] == sha((dest / "review.json").read_bytes())
    pinned = {f.name: f.read_bytes() for f in dest.iterdir() if f.is_file()}
    again = run(tmp_path, *args, "--json")
    assert again.returncode == 2 and not again.stdout and again.stderr
    failed(run(tmp_path, *args, "--answer=3"), "compare", "OUTPUT_EXISTS", "--out")
    assert pinned == {f.name: f.read_bytes() for f in dest.iterdir() if f.is_file()}
    read = run(
        tmp_path, "inspect", f"./{dest.name}", "--answer=3", "--expect", answer["review_sha256"]
    )
    assert machine(read, "inspect", status, rc)["summary"] == answer["summary"]
    wrong = run(tmp_path, "inspect", dest, "--answer=3", "--expect", "0" * 64)
    failed(wrong, "inspect", "EXPECT_MISMATCH", "review.json")


@pytest.fixture
def live(tmp_path):
    root = tmp_path / PRIVATE
    root.mkdir()
    prepare(root)
    good = producer(root, f"-{PRIVATE}")
    with good.open("a") as stream:
        stream.write(f"print({PRIVATE!r}, file=sys.stderr)\n")
    capture(root, good, "ref")
    return root, good


def capture(root, exe, folder):
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        "pictures",
        "--program",
        f"./{exe.name}",
        "--out",
        folder,
        cwd=root,
        env=LOCAL,
    )


def ci(root, exe, dest, *, prev=None, ref="ref", digest=None, job=None, rev=REV, mode="--answer=3"):
    args = [
        "ci",
        "--suite",
        "spec/suite.json",
        "--policy",
        "spec/full.json",
        "--images",
        "pictures",
        "--ref",
        ref,
        "--program",
        f"./{exe.name}",
        "--program-sha256",
        digest or sha(exe.read_bytes()),
        "--revision",
        rev,
        "--job-id",
        job or f"219.2.{dest}",
        "--out",
        dest,
        "--no-html",
        mode,
    ]
    if prev:
        args.extend(["--previous", root / prev / "report.json"])
    return run(root, *args, env={**ENV, "GITHUB_SHA": rev})


def test_ci_bound_only_after_live_capture_and_controlled_reference_update(live):
    root, good = live
    fault = producer(root, "fault", "x[:,::-1]")
    old_pin = sha((root / "ref/run.json").read_bytes())
    first = machine(ci(root, fault, "red"), "ci", "DIFF", 1)
    assert first["decision"] == "HOLD"
    assert first["checks"]["history"] == "NONE"
    assert first["checks"]["build"] == "LIVE_VERIFIED"
    assert first["ref_sha256"] == old_pin
    assert first["previous_build_sha256"] is None and first["changes_sha256"] is None
    rev2 = "7" * 40
    good_job = ci(root, good, "green", prev="red", rev=rev2)
    same = machine(good_job, "ci", "PASS", 0)
    assert same["decision"] == "PASS_IN_SCOPE"
    assert same["checks"]["history"] == "REPORT_ONLY"
    assert same["checks"]["build"] == "LIVE_VERIFIED"
    assert same["revision"] == rev2 and same["job_id_sha256"] == sha(b"219.2.green")
    assert same["program_sha256"] == sha(good.read_bytes())
    assert same["ref_sha256"] == old_pin
    assert same["previous_build_sha256"] == sha((root / "red/build.json").read_bytes())
    for name in ("build", "report", "changes"):
        assert same[f"{name}_sha256"] == sha((root / f"green/{name}.json").read_bytes())
    validate("report", load(root / "green/report.json"))
    assert not (root / "green/review.json").exists()
    assert not (root / "green/index.html").exists()
    a = load(root / "red/build.json")["capture"]["identity"]["cases"]
    b = load(root / "green/build.json")["capture"]["identity"]["cases"]
    assert {c["challenge"] for c in a}.isdisjoint(c["challenge"] for c in b)
    read = failed(
        run(root, "inspect", "green", "--answer=3"), "inspect", "BUILD_BOUND", "build.json"
    )
    assert "ci --previous" in read["next_step"]
    capture(root, good, "new-ref")
    blocked = ci(root, good, "rotated", prev="green", ref="new-ref")
    failed(blocked, "ci", "REFERENCE_CHANGED", "--ref")
    assert not (root / "rotated").exists()
    reset = machine(ci(root, good, "reset", ref="new-ref"), "ci", "PASS", 0)
    assert reset["ref_sha256"] != old_pin and reset["checks"]["history"] == "NONE"
    assert reset["previous_build_sha256"] is None and not (root / "reset/changes.json").exists()
    assert sha((root / "ref/run.json").read_bytes()) == old_pin


def test_ci_rejects_wrong_program_bad_arguments_and_stale_archive(live):
    root, good = live
    legacy = ci(root, good, "legacy", mode="--json")
    assert legacy.returncode == 0
    assert legacy.stdout == (root / "legacy/report.json").read_bytes()
    bad = ci(root, good, "bad", digest="0" * 64, mode="--json")
    assert bad.returncode == 2 and not bad.stdout and bad.stderr
    failed(ci(root, good, "bad", digest="0" * 64), "ci", "PROGRAM_MISMATCH", "--program-sha256")
    failed(run(root, "ci", "--answer=3", "--json"), "ci", "INVALID_ARGUMENT", "arguments")
    stale = ci(root, good, "replay", prev="legacy", job="219.2.legacy")
    failed(stale, "ci", "JOB_REUSED", "--job-id")
    record = root / "legacy/build.json"
    initial = record.read_bytes()
    record.unlink()
    failed(ci(root, good, "lost", prev="legacy"), "ci", "PREVIOUS_BUILD_MISSING", "build.json")
    record.write_bytes(initial)
    data = load(record)
    data["report_sha256"] = "0" * 64
    write(record, data)
    failed(ci(root, good, "mixed", prev="legacy"), "ci", "PREVIOUS_BUILD_MISMATCH", "build.json")
    for name in ("bad", "replay", "lost", "mixed"):
        assert not (root / name).exists()


def test_ci_incomplete_is_bound_but_not_an_approval(live):
    root, good = live
    ref = load(root / "ref/run.json")
    (root / "ref" / ref["cases"][0]["stages"]["model_input"]["file"]).unlink()
    out = machine(ci(root, good, "missing"), "ci", "INCOMPLETE", 2)
    assert out["checks"]["build"] == "LIVE_VERIFIED"
    assert out["decision"] == "HOLD"
    assert out["summary"]["incomplete"] == 1
    assert out["report_sha256"] == sha((root / "missing/report.json").read_bytes())
    failed(ci(root, good, "repeat", prev="missing"), "ci", "PREVIOUS_INCOMPLETE", "--previous")


@pytest.mark.parametrize(
    ("shape", "dtype", "reason"),
    [
        ((4, 5, 1), "<f4", "UNSUPPORTED_LAYOUT"),
        ((4, 5, 3), "<f8", "UNSUPPORTED_FORMAT"),
        ((1, 3, 4, 3), "<f4", "LAYOUT_AMBIGUOUS"),
        (None, None, "INPUT_MISSING"),
    ],
)
def test_bad_array_preserves_side_and_hides_untrusted_path(tmp_path, shape, dtype, reason):
    source = tmp_path / "input.npy"
    np.save(source, np.zeros((4, 5, 3), dtype="<f4"))
    candidate = tmp_path / f"-{PRIVATE}.npy"
    if shape:
        np.save(candidate, np.zeros(shape, dtype=dtype))
    proc = run(tmp_path, "diff", source, f"./{candidate.name}", "--answer=3")
    failed(proc, "diff", reason, "cand")


def test_recomputed_history_distinguishes_missing_and_incomplete(tmp_path):
    pair = Pair(tmp_path)
    pair.prepare()
    args = ("recheck", *INPUTS, "--previous-run", "old", "--answer=3", "--out", "new")
    failed(run(tmp_path, *args), "recheck", "PREVIOUS_MISSING", "--previous-run")
    old = tmp_path / "old"
    old.mkdir()
    failed(run(tmp_path, *args), "recheck", "PREVIOUS_MISSING", "--previous-run")
    shutil.copytree(tmp_path / "c", old, dirs_exist_ok=True)
    data = load(old / "run.json")
    data["run_id"] = "earlier"
    write(old / "run.json", data)
    (old / data["cases"][0]["stages"]["model_input"]["file"]).unlink()
    failed(run(tmp_path, *args), "recheck", "PREVIOUS_INCOMPLETE", "--previous-run")
    assert not (tmp_path / "new").exists()


def test_existing_destination_blocks_even_a_trusted_producer(live):
    root, good = live
    already = root / "collision"
    already.mkdir()
    marker = already / "keep"
    marker.write_bytes(b"original")
    with good.open("a") as stream:
        stream.write("from pathlib import Path\nPath('ran').touch()\n")
    failed(ci(root, good, "collision"), "ci", "OUTPUT_EXISTS", "--out")
    assert marker.read_bytes() == b"original"
    assert not (root / "ran").exists()


def test_ci_execution_failure_is_private_and_has_no_business_verdict(live):
    root, good = live
    with good.open("a") as stream:
        stream.write("raise SystemExit(9)\n")
    doc = failed(ci(root, good, "crash"), "ci", "CAPTURE_FAILED", "--program")
    assert doc["error"]["side"] == "cand"
    assert not (root / "crash").exists()
    assert not list(root.glob(".pixelaudit-*"))


def test_ci_context_and_build_policy_cannot_be_bypassed(live):
    root, good = live
    failed(ci(root, good, "wrong", job="999.2.wrong"), "ci", "JOB_MISMATCH", "--job-id")
    failed(ci(root, good, "wrong", rev="0" * 40), "ci", "REVISION_MISMATCH", "--revision")
    denied = run(root, "inspect", "ref", "--answer=3", env=ENV)
    failed(denied, "inspect", "BUILD_REQUIRED", "build")
    denied = run(root, "compare", *INPUTS, "--out", "fallback", "--answer=3", env=ENV)
    failed(denied, "compare", "BUILD_REQUIRED", "build")
    assert not (root / "fallback").exists()
    assert not (root / "wrong").exists()


def test_legacy_wrapper_and_short_answer_never_accept_tampered_changes(live):
    root, good = live
    machine(ci(root, good, "base"), "ci", "PASS", 0)
    machine(ci(root, good, "second", prev="base"), "ci", "PASS", 0)
    changes = root / "second/changes.json"
    changes.write_bytes(changes.read_bytes() + b" ")
    proc = ci(root, good, "rejected", prev="second")
    failed(proc, "ci", "PREVIOUS_CHANGES_MISMATCH", "changes.json")
    old = ci(root, good, "rejected", prev="second", mode="--json")
    assert old.returncode == 2 and old.stderr and not old.stdout
    assert not (root / "rejected").exists()


def test_mid_write_failure_never_publishes_partial_output(tmp_path):
    import resource
    import signal

    def limit_file_size():
        # Local child only. Exercise a failed write without filling the user's disk.
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (128, 128))

    Pair(tmp_path).prepare()
    proc = subprocess.run(
        [BIN, "compare", *INPUTS, "--answer=3", "--out", "blocked"],
        cwd=tmp_path,
        env=LOCAL,
        capture_output=True,
        preexec_fn=limit_file_size,
        timeout=30,
    )
    failed(proc, "compare", "OUTPUT_WRITE", "--out")
    assert not (tmp_path / "blocked").exists()
    assert not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize("command", ["ci", "compare", "recheck", "pair", "diff", "inspect"])
def test_invalid_or_conflicting_arguments_are_machine_readable(tmp_path, command):
    proc = run(tmp_path, command, "--answer=3", "--answer=3", PRIVATE)
    failed(proc, command, "INVALID_ARGUMENT", "arguments")


def _unique(items):
    fields = dict(items)
    if len(items) != len(fields):
        raise ValueError("duplicate field")
    return fields


def _accept_current_result(proc, directory, pins):
    """Independent consumer. A stored report is never a replacement for a fresh invocation."""
    if proc is None or proc.returncode != 0 or proc.stderr or not proc.stdout:
        return False
    try:
        v = json.loads(proc.stdout, object_pairs_hook=_unique)
        report = directory / "report.json"
        build = directory / "build.json"
        expected = {
            "format": "pixelaudit.answer/3",
            "command": "ci",
            "status": "PASS",
            "operation_status": "OK",
            "exit_code": 0,
            "decision": "PASS_IN_SCOPE",
            "report_sha256": sha(report.read_bytes()),
            "build_sha256": sha(build.read_bytes()),
            **pins,
        }
        return (
            isinstance(v, dict)
            and all(type(v[k]) is type(value) and v[k] == value for k, value in expected.items())
            and v["checks"]["build"] == "LIVE_VERIFIED"
            and v["checks"]["history"] == "NONE"
            and "error" not in v
            and load(build)["report_sha256"] == expected["report_sha256"]
            and load(report)["status"] == "PASS"
        )
    except (KeyError, TypeError, ValueError, OSError):
        return False


def test_caller_never_approves_an_empty_truncated_or_stale_result(live):
    root, good = live
    job = ci(root, good, "current")
    directory = root / "current"
    pins = {
        "revision": REV,
        "job_id_sha256": sha(b"219.2.current"),
        "program_sha256": sha(good.read_bytes()),
        "ref_sha256": sha((root / "ref/run.json").read_bytes()),
        "suite_sha256": sha((root / "spec/suite.json").read_bytes()),
        "policy_sha256": sha((root / "spec/full.json").read_bytes()),
    }
    assert _accept_current_result(job, directory, pins)
    assert not _accept_current_result(None, directory, pins)
    assert not _accept_current_result(job, directory, {**pins, "job_id_sha256": sha(b"219.2.next")})
    for payload in [
        b"",
        job.stdout[:-6],
        job.stdout * 2,
        b'{"status":"ERROR",' + job.stdout[1:],
        b'{"decision":"PASS_IN_SCOPE","status":"PASS"}',
        (directory / "report.json").read_bytes(),
        json.dumps({**json.loads(job.stdout), "report_sha256": "0" * 64}).encode(),
        json.dumps({**json.loads(job.stdout), "build_sha256": "0" * 64}).encode(),
        json.dumps({**json.loads(job.stdout), "exit_code": False}).encode(),
        run(root, "ci", "--answer=3").stdout,
    ]:
        forged = subprocess.CompletedProcess([], 0, payload, b"")
        assert not _accept_current_result(forged, directory, pins)
    for rc in (1, 2, -9):
        assert not _accept_current_result(
            subprocess.CompletedProcess([], rc, job.stdout, b""), directory, pins
        )
    (directory / "report.json").write_bytes(b"{}")
    assert not _accept_current_result(job, directory, pins)


@pytest.mark.parametrize(
    ("mode", "reason", "target"),
    [
        ("bad-image", "SOURCE_MISMATCH", "--images"),
        ("missing-images", "INPUT_MISSING", "--images"),
        ("missing-ref", "INPUT_MISSING", "--ref"),
        ("missing-suite", "INPUT_MISSING", "--suite"),
        ("missing-policy", "INPUT_MISSING", "--policy"),
    ],
)
def test_ci_input_label_is_fixed_even_before_the_producer_starts(live, mode, reason, target):
    root, good = live
    if mode == "bad-image":
        (root / "pictures/secret name.png").write_bytes(b"stale")
    else:
        changed = {
            "missing-images": "pictures",
            "missing-ref": "ref/run.json",
            "missing-suite": "spec/suite.json",
            "missing-policy": "spec/full.json",
        }[mode]
        (root / changed).rename(root / "moved")
    failed(ci(root, good, "rejected"), "ci", reason, target)
    assert not (root / "rejected").exists()


def test_ci_contract_rejects_contradictory_and_overpermissive_outputs(live):
    root, good = live
    value = machine(ci(root, good, "control"), "ci", "PASS", 0)
    held = failed(
        ci(root, good, "error", digest="0" * 64), "ci", "PROGRAM_MISMATCH", "--program-sha256"
    )
    for inconsistent in [
        {**value, "exit_code": 2},
        {**value, "status": "DIFF"},
        {**value, "decision": "HOLD"},
        {**value, "checks": {**value["checks"], "build": "NOT_VERIFIED"}},
        {**value, "changes_sha256": "0" * 64},
        {**value, "checks": {**value["checks"], "history": "REPORT_ONLY"}},
        {**held, "decision": "PASS_IN_SCOPE"},
        {**held, "error": {**held["error"], "can_continue": True}},
        {**held, "checks": {**held["checks"], "build": "LIVE_VERIFIED"}},
        {**held, "report_sha256": "0" * 64},
    ]:
        with pytest.raises(jsonschema.ValidationError):
            validate("answer-v3", inconsistent)


def test_ci_rechecks_reject_engine_and_policy_changes(live):
    root, good = live
    machine(ci(root, good, "baseline"), "ci", "PASS", 0)
    policy = root / "spec/full.json"
    saved = policy.read_bytes()
    current = load(policy)
    current["atol"] = 0
    write(policy, current)
    failed(ci(root, good, "policy", prev="baseline"), "ci", "POLICY_CHANGED", "--policy")
    policy.write_bytes(saved)
    archive = root / "prior"
    shutil.copytree(root / "baseline", archive)
    old = load(archive / "report.json")
    old["engine_version"] = "0.1.0-alpha.1"
    write(archive / "report.json", old)
    failed(ci(root, good, "engine", prev="prior"), "ci", "ENGINE_CHANGED", "--previous")
    assert not (root / "engine").exists() and not (root / "policy").exists()
