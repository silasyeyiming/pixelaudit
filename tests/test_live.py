"""End-to-end CI provenance and real producer invocations, no mock verifier."""

import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image
from test_protocol import ROOT, invoke, load, sha, validate, write

REV = "abcde123" * 5
ENV = {
    **os.environ,
    "GITHUB_ACTIONS": "true",
    "GITHUB_SHA": REV,
    "GITHUB_RUN_ID": "219",
    "GITHUB_RUN_ATTEMPT": "2",
    "PIXELAUDIT_REQUIRE_BUILD": "1",
    "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
}
LOCAL = {k: v for k, v in ENV.items() if k not in {"GITHUB_ACTIONS", "PIXELAUDIT_REQUIRE_BUILD"}}


def script(root, name, body):
    path = root / name
    path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
    path.chmod(0o755)
    return path


def producer(root, name, transform="x"):
    path = root / name
    path.write_text(f"""#!/usr/bin/env python3
import sys
sys.path.insert(0,{str(ROOT / "adapters/python")!r})
from pixelaudit_capture import Live
from PIL import Image
import numpy as np
job=Live()
with Image.open(job.input) as img:
    a=np.asarray(img.convert("RGB"))
job.image("decoded",a[:,:,::-1])
job.image("resized",a[:,:,::-1])
job.image("letterbox",a[:,:,::-1])
job.geometry([a.shape[1],a.shape[0]],[0,0,0,0])
x=a.transpose(2,0,1)[None].astype("<f4")/255
job.tensor({transform})
print('ignored child stdout')
""")
    path.chmod(0o755)
    return path


def prepare(root):
    images = root / "pictures"
    images.mkdir()
    Image.fromarray(np.arange(60, dtype=np.uint8).reshape(4, 5, 3)).save(images / "secret name.png")
    invoke(0, "init", "--images", images, "--width", 5, "--height", 4, "-o", root / "spec")
    return images


@pytest.fixture
def project(tmp_path):
    images = prepare(tmp_path)
    prog = producer(tmp_path, "good pipeline")
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--program",
        prog,
        "--out",
        "ref",
        cwd=tmp_path,
        env=LOCAL,
    )
    return tmp_path


def ci(
    root,
    rc,
    exe,
    name,
    *,
    job=None,
    revision=REV,
    prev=None,
    expected=None,
    extra=(),
    env=ENV,
    valid=None,
):
    args = [
        "ci",
        "--suite",
        "spec/suite.json",
        "--images",
        "pictures",
        "--policy",
        "spec/full.json",
        "--ref",
        "ref",
        "--program",
        exe,
        "--program-sha256",
        sha(exe.read_bytes()) if expected is None else expected,
        "--revision",
        revision,
        "--job-id",
        job or f"219.2.{name}",
        "-o",
        name,
        "--json",
        *extra,
    ]
    if prev:
        args += ["--previous", root / prev / "report.json"]
    r = invoke(rc, *args, cwd=root, env=env)
    if valid is False or (valid is None and rc == 2):
        assert not r.stdout and not (root / name).exists()
        assert not list(root.glob(".pixelaudit-*"))
        return r.stderr
    out = root / name
    report = load(out / "report.json")
    validate("report", report)
    assert r.stdout == (out / "report.json").read_bytes()
    assert report["exit_code"] == rc
    build = load(out / "build.json")
    assert build["report_sha256"] == sha(r.stdout)
    assert build["capture"]["run_sha256"] == report["cand_sha256"]
    identity = build["capture"]["identity"]
    assert identity["program_sha256"] == sha(exe.read_bytes())
    assert identity["job"] == dict(job_id=job or f"219.2.{name}", revision=revision)
    assert identity["suite_sha256"] == report["suite_sha256"]
    assert all(
        "secret name" not in p.read_text() and str(root) not in p.read_text()
        for p in out.glob("*")
        if p.is_file()
    )
    assert not list(out.rglob("*.npy"))
    if prev:
        assert build["changes_sha256"] == sha((out / "changes.json").read_bytes())
        assert build["previous_build_sha256"] == sha((root / prev / "build.json").read_bytes())
    return identity


def test_live_recheck_legitimate_new_capture_and_rerun(project):
    old = producer(project, "new candidate", "x[:,::-1]")
    a = ci(project, 1, old, "red")
    good = project / "good pipeline"
    b = ci(project, 0, good, "green", prev="red")
    c = ci(project, 0, good, "again", prev="green", extra=("--no-html",))
    assert [v["change"] for v in load(project / "green/changes.json")["cases"]] == ["resolved"]
    assert [v["change"] for v in load(project / "again/changes.json")["cases"]] == ["unchanged"]
    assert not (project / "again/index.html").exists()
    assert len({r["cases"][0]["challenge"] for r in (a, b, c)}) == 3
    assert b["cases"][0]["model_input_sha256"] == c["cases"][0]["model_input_sha256"]
    assert not json.loads(
        (project / "green/index.html")
        .read_text()
        .split('id="payload" type="application/json">')[1]
        .split("</script>")[0]
    )[0]["preview"]["local"]


def test_repacked_old_good_run_cannot_close_ci_failure(project):
    live = producer(project, "bad", "x[:,::-1]")
    ci(project, 1, live, "bad-result")
    shutil.copytree(project / "ref", project / "repacked")
    p = project / "repacked/run.json"
    run = load(p)
    run["run_id"] = "new-label"
    write(p, run)
    args = [
        "recheck",
        "--suite",
        "spec/suite.json",
        "--policy",
        "spec/full.json",
        "--ref",
        "ref",
        "--cand",
        "repacked",
        "--previous",
        "bad-result/report.json",
        "-o",
        "bypass",
    ]
    for env, code in ((ENV, b"MISSING"), (LOCAL, b"BASELINE_CHANGED")):
        assert code in invoke(2, *args, env=env, cwd=project).stderr
        assert not (project / "bypass").exists()
    assert b"--cand" in ci(
        project, 2, live, "reuse", prev="bad-result", extra=("--cand", "repacked")
    )
    assert b"BASELINE_CHANGED" in ci(
        project, 2, live, "same-job", prev="bad-result", job="219.2.bad-result"
    )


def test_previous_recheck_with_stale_attached_changes(project):
    live = project / "good pipeline"
    ci(project, 0, live, "first")
    ci(project, 0, live, "second", prev="first")
    history = project / "second/changes.json"
    shutil.copyfile(history, project / "first/changes.json")
    assert b"BASELINE_CHANGED" in ci(project, 2, live, "extraneous", prev="first")
    saved = history.rename(project / "original.json")
    history.symlink_to(saved)
    assert b"BASELINE_CHANGED" in ci(project, 2, live, "linked", prev="second")
    history.unlink()
    with history.open("xb") as f:
        f.truncate((8 << 20) + 1)
    assert b"BASELINE_CHANGED" in ci(project, 2, live, "oversized", prev="second")
    history.write_text("{}\n")
    assert b"BASELINE_CHANGED" in ci(project, 2, live, "mixed", prev="second")
    history.unlink()
    ci(project, 0, live, "minimal", prev="second")


def test_old_header_cannot_replace_a_fresh_tensor_and_mark_it_resolved(project):
    # Same numeric payload as the reference but a different observed shape.
    wrong = producer(project, "wrong-shape", "x.reshape(1,3,5,4)")
    ci(project, 1, wrong, "baseline")
    stage = load(project / "baseline/report.json")["cases"][0]["stages"]["model_input"]
    assert stage["codes"] == ["SHAPE"]
    replace = script(
        project,
        "copy-after-tap",
        './wrong-shape\ncp ref/data/0000-model_input.npy "$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy"',
    )
    assert b"HASH" in ci(project, 2, replace, "replaced", prev="baseline")
    ci(project, 0, project / "good pipeline", "fresh", prev="baseline")
    assert load(project / "fresh/changes.json")["cases"][0]["change"] == "resolved"


@pytest.mark.parametrize(
    "action",
    [
        *[
            f'printf "\\\\177" | dd of="$stem.{stage}.npy" bs=1 seek=128 conv=notrunc'
            for stage in ("decoded", "resized", "letterbox")
        ],
        'echo >> "$stem.geometry.json"',
        'rm "$stem.resized.npy"',
        'line=$(head -n 1 "$stem.receipt.txt")\necho "$line" >> "$stem.receipt.txt"',
        'echo "pixelaudit.live/1 $PIXELAUDIT_CHALLENGE $PIXELAUDIT_CASE 0" > "$stem.receipt.txt"',
    ],
)
def test_every_declared_live_member_must_match_its_receipt(project, action):
    prog = script(
        project,
        "after-tap",
        '"./good pipeline"\nstem="$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE"\n' + action,
    )
    assert b"HASH" in ci(project, 2, prog, "invalid")


@pytest.mark.parametrize(
    "field",
    ["missing", "report", "capture", "program", "challenge", "revision", "source", "digest", "job"],
)
def test_previous_build_must_match_original_evidence(project, field):
    live = project / "good pipeline"
    ci(project, 0, live, "old")
    p = project / "old/build.json"
    d = load(p)
    j = d["capture"]["identity"]
    if field == "missing":
        p.unlink()
    elif field == "report":
        with (p.parent / "report.json").open("a") as f:
            f.write(" ")
    else:
        if field == "capture":
            d["capture"]["run_sha256"] = "b" * 64
        if field == "program":
            j["program_sha256"] = "b" * 64
        if field == "challenge":
            j["cases"][0]["challenge"] = "b" * 64
        if field == "revision":
            j["job"]["revision"] = "a" * 40
        if field == "source":
            j["cases"][0]["source_sha256"] = "b" * 64
        if field == "digest":
            d["report_sha256"] = "a" * 64
        if field == "job":
            j["job"]["job_id"] = "other"
        write(p, d)
    assert b"BASELINE_CHANGED" in ci(project, 2, live, "new", prev="old")


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        (dict(expected="f" * 64), b"HASH"),
        (dict(job="219.1.old"), b"HASH"),
        (dict(revision="1" * 40), b"HASH"),
        (dict(revision="0" * 40), b"SCHEMA"),
        (dict(revision="0" * 64), b"SCHEMA"),
        (dict(revision="abc"), b"SCHEMA"),
        (dict(job="../bad"), b"SCHEMA"),
        (dict(env={k: v for k, v in ENV.items() if k != "GITHUB_RUN_ID"}), b"MISSING"),
    ],
)
def test_expected_identity_checked_before_launch(project, kw, code):
    exe = script(project, "observer", "touch started")
    assert code in ci(project, 2, exe, "invalid", **kw)
    assert not (project / "started").exists()


@pytest.mark.parametrize(
    ("action", "code"),
    [
        ("exit 0", b"MISSING"),
        ("exit 1", b"IO"),
        ('"./good pipeline"\\nexit 37', b"IO"),
        ('touch "$PIXELAUDIT_OUTPUT/old.model_input.npy"', b"HASH"),
        (
            'cp ref/data/0000-model_input.npy "$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy"',
            b"MISSING",
        ),
        (
            '"./good pipeline"\\necho old > "$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.receipt.txt"',
            b"HASH",
        ),
        (
            '"./good pipeline"\\nprintf "\\\\x01" | dd of="$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy" bs=1 seek=128 conv=notrunc',
            b"HASH",
        ),
        ('cp ref/data/0000-model_input.npy "$PIXELAUDIT_OUTPUT/model_input.npy"', b"HASH"),
        (
            'ln -s "$PWD/ref/data/0000-model_input.npy" "$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy"',
            b"UNSAFE_PATH",
        ),
        (
            'ln ref/data/0000-model_input.npy "$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy"',
            b"UNSAFE_PATH",
        ),
        ('echo damaged >"$PIXELAUDIT_INPUT"', b"SOURCE_MISMATCH"),
        ('echo oops >"$PIXELAUDIT_OUTPUT/$PIXELAUDIT_CHALLENGE.model_input.npy"', b"SCHEMA"),
        ('"./good pipeline"\\necho "# modified producer" >> "$0"', b"HASH"),
    ],
)
def test_live_collection_rejects_replay_and_bad_children(project, action, code):
    exe = script(project, "program", action.replace("\\n", "\n"))
    assert code in ci(project, 2, exe, "invalid")


def test_live_missing_evidence_still_incomplete(project):
    identity = ci(project, 2, ROOT / "examples/reference.py", "partial", valid=True)
    assert identity["cases"]
    assert load(project / "partial/report.json")["status"] == "INCOMPLETE"


def test_changed_or_extra_image_stops_before_launch(project):
    exe = script(project, "observe", "touch started")
    image = project / "pictures/secret name.png"
    other = image.with_name("other.png")
    shutil.copyfile(image, other)
    assert b"CASE_SET" in ci(project, 2, exe, "extra")
    other.unlink()
    image.write_bytes(b"bad image")
    assert b"SOURCE_MISMATCH" in ci(project, 2, exe, "changed")
    assert not (project / "started").exists()


def test_pair_auto_full_dedup_and_atomic_failures(tmp_path):
    images = prepare(tmp_path)
    shutil.copyfile(images / "secret name.png", images / "same bytes.png")
    good = producer(tmp_path, "good app")
    bad = producer(tmp_path, "bad app", "x[:,::-1]")
    args = [
        "pair",
        "--images",
        images,
        "--ref-program",
        good,
        "--width",
        5,
        "--height",
        4,
        "--full",
        "--cand-program",
    ]
    invoke(1, *args, bad, "-o", "trial", cwd=tmp_path, env=LOCAL)
    root = tmp_path / "trial"
    assert load(root / "report/report.json")["mode"] == "full"
    for side in ("ref", "cand"):
        d = load(root / side / "capture.json")["identity"]
        assert d["job"] is None
        assert len({q["id"] for q in d["cases"]}) == 2
        assert len({q["challenge"] for q in d["cases"]}) == 2
        assert len({q["source_sha256"] for q in d["cases"]}) == 1
    invoke(2, *args, good, "-o", "trial", cwd=tmp_path, env=LOCAL)
    exe = script(tmp_path, "failed", "exit 9")
    invoke(2, *args, exe, "-o", "failed-run", cwd=tmp_path, env=LOCAL)
    assert not (tmp_path / "failed-run").exists()
    assert not list(tmp_path.glob(".pixelaudit-*"))


def test_timeout_and_producer_refusal(project):
    exe = script(project, "slow", "exec sleep 3")
    assert b"IO" in ci(project, 2, exe, "failed", extra=("--timeout", 1))
    alias = project / "linked"
    alias.symlink_to(exe)
    assert b"UNSAFE_PATH" in ci(project, 2, alias, "failed")


def test_timeout_stops_the_wrapped_producer(project):
    # A wrapper that launches a worker and waits for it is common in CI.
    # A stray worker would hold the caller's stderr pipe open until it
    # completed, leaving this marker before invoke() returned.
    exe = script(project, "wrapper", "(sleep 2 && touch orphaned) &\nwait")
    assert b"IO" in ci(project, 2, exe, "timeout", extra=("--timeout", 1))
    assert not (project / "orphaned").exists()


def test_ci_example_needs_explicit_source_revision_outside_checkout(tmp_path):
    extracted = tmp_path / "archive" / "examples"
    extracted.mkdir(parents=True)
    script_path = shutil.copy2(ROOT / "examples/ci.sh", extracted)
    proc = subprocess.run(
        [script_path, tmp_path / "job"],
        env={k: v for k, v in LOCAL.items() if k != "GITHUB_SHA"},
        capture_output=True,
        timeout=5,
    )
    assert proc.returncode == 2
    assert b"set GITHUB_SHA" in proc.stderr
    assert not (tmp_path / "job").exists()
