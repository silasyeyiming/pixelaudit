"""Exercise the real runner and the old two-run compatibility boundary."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_live import ENV, LOCAL, REV, prepare, producer
from test_protocol import BIN, ROOT, invoke, load, sha

GATE = ROOT / "examples/verified_ci.py"


def signature(p):
    return sha(Path(p).read_bytes())


def environment(here, name, executable, prior=None):
    settings = dict(
        ENV,
        PIXELAUDIT_BIN=str(BIN),
        PIXELAUDIT_SHA256=signature(BIN),
        SUITE=str(here / "spec/suite.json"),
        POLICY=str(here / "spec/full.json"),
        FIXED_REF=str(here / "ref"),
        IMAGES=str(here / "pictures"),
        SUITE_SHA256=signature(here / "spec/suite.json"),
        POLICY_SHA256=signature(here / "spec/full.json"),
        REF_SHA256=signature(here / "ref/run.json"),
        ANSWER_SCHEMA=str(ROOT / "contracts/answer-v3.schema.json"),
        REVISION=REV,
        JOB_ID="219.2." + name,
        LOG=str(here / (name + "-log")),
        OUT=str(here / name),
        RUN_MODE="recheck" if prior is not None else "baseline",
        BUILT_PROGRAM=str(executable),
        BUILT_SHA256=signature(executable),
    )
    if prior is not None:
        settings.update(
            PREVIOUS_DIR=str(prior),
            PREVIOUS_REPORT_SHA256=signature(prior / "report.json"),
            PREVIOUS_BUILD_SHA256=signature(prior / "build.json"),
        )
    return settings


def dispatch(env, expected, launched, *, command=None):
    root = Path(env["OUT"]).parent
    mark = root / "invocations"
    calls = mark.stat().st_size if mark.exists() else 0
    proc = subprocess.run(
        command or [sys.executable, "-I", "-B", "-O", GATE],
        env=env,
        cwd=root,
        capture_output=True,
        timeout=40,
    )
    assert proc.returncode == expected and proc.stdout == proc.stderr == b"", proc
    assert (mark.stat().st_size if mark.exists() else 0) == calls + launched
    return Path(env["LOG"])


@pytest.fixture(scope="module")
def orders(tmp_path_factory):
    root = tmp_path_factory.mktemp("approved baseline")
    images = prepare(root)
    good = producer(root, "good")
    bad = producer(root, "bad", "1-x")
    for entry in (good, bad):
        entry.write_text(
            entry.read_text().replace(
                "job=Live()",
                """with open("invocations","ab") as f:
    f.write(b"x")
job=Live()""",
            )
        )
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--program",
        good,
        "--out",
        "ref",
        cwd=root,
        env=LOCAL,
    )
    dispatch(environment(root, "bad-output", bad), 1, 1)
    dispatch(environment(root, "resolved", good, root / "bad-output"), 0, 1)
    assert load(root / "resolved/changes.json")["cases"][0]["change"] == "resolved"
    return root, good


def test_strict_checkremoved_refuses_before_launch_and_old_gate_holds(orders):
    root, good = orders
    prior = root / "removed"
    shutil.copytree(root / "resolved", prior)
    (prior / "changes.json").unlink()
    doc = (ROOT / "docs/CI.md").read_text()
    shell = re.findall(r"```bash\n(.*?)```", doc, re.S)[0]
    # Only the pre-reviewed, pinned example can be executed, never a batch's text.
    assert sha(shell.encode()) == "618c730dbef21e42deebdec3aff689dd697e57de4717699b9df1e38e4708c05f"
    old = environment(root, "old-complete", good, prior)
    log = dispatch(old, 2, 1, command=["/bin/bash", "-c", shell])
    assert (log / "exit-code").read_text().strip() == "0"
    assert load(log / "answer.json")["decision"] == "PASS_IN_SCOPE"
    strict = environment(root, "checkremoved", good, prior)
    assert not dispatch(strict, 2, 0).exists()
    assert not Path(strict["OUT"]).exists()


def test_accepted_two_builds_and_incomplete_not_reusable(orders):
    root, good = orders
    env = environment(root, "current", good, root / "resolved")
    log = dispatch(env, 0, 1)
    doc = load(log / "answer.json")
    assert doc["previous_build_sha256"] == env["PREVIOUS_BUILD_SHA256"]
    assert doc["changes_sha256"] == signature(root / "current/changes.json")
    gap = root / "gap"
    gap.write_text(good.read_text().replace('job.image("decoded",a[:,:,::-1])', ""))
    gap.chmod(0o700)
    out = dispatch(environment(root, "missing", gap), 2, 1)
    assert load(out / "answer.json")["status"] == "INCOMPLETE"
    assert not dispatch(environment(root, "again", good, root / "missing"), 2, 0).exists()


@pytest.mark.parametrize(
    "name",
    [
        "PIXELAUDIT_SHA256",
        "BUILT_SHA256",
        "SUITE_SHA256",
        "POLICY_SHA256",
        "REF_SHA256",
        "PREVIOUS_BUILD_SHA256",
        "PREVIOUS_REPORT_SHA256",
        "JOB_ID",
        "RUN_MODE",
        "PREVIOUS_DIR",
    ],
)
def test_unapproved_prerequisites_never_launch(orders, name):
    root, good = orders
    env = environment(root, "bad-" + name, good, root / "resolved")
    env[name] = {
        "JOB_ID": "219.2.resolved",
        "RUN_MODE": "auto",
        "PREVIOUS_DIR": str(root / "none"),
    }.get(name, "0" * 64)
    assert not dispatch(env, 2, 0).exists()


@pytest.mark.parametrize("defect", ["extra", "corrupt", "symlink", "duplicated", "dangling"])
def test_changes_must_be_the_declared_regular_file(orders, defect):
    root, good = orders
    old = root / ("prior-" + defect)
    shutil.copytree(root / ("bad-output" if defect == "extra" else "resolved"), old)
    changes = old / "changes.json"
    if defect == "extra":
        shutil.copy2(root / "resolved/changes.json", changes)
    elif defect == "corrupt":
        changes.write_bytes(changes.read_bytes() + b" ")
    elif defect == "duplicated":
        build = old / "build.json"
        build.write_text('{"format":"pixelaudit.build/1",' + build.read_text()[1:])
    else:
        changes.unlink()
        changes.symlink_to(root / ("resolved/changes.json" if defect == "symlink" else "absent"))
    assert not dispatch(environment(root, "check-" + defect, good, old), 2, 0).exists()


@pytest.mark.parametrize(
    "mutation",
    [
        "empty",
        "second",
        "process",
        "task",
        "shape",
        "base",
        "side",
        "post",
        "count",
        "truncated",
        "report",
    ],
)
def test_wrong_output_is_never_an_approval(orders, mutation):
    """A controlled faulty CLI wrapper delegates to the trusted CLI, then alters one result."""
    root, good = orders
    env = environment(root, "injected-" + mutation, good, root / "resolved")
    wrapper = root / ("shim-" + mutation)
    wrapper.write_text(f"""#!/usr/bin/env python3
import json,os,subprocess,sys
from pathlib import Path
result=subprocess.run([{str(BIN)!r},*sys.argv[1:]],capture_output=True)
if result.returncode: sys.exit(3)
answer=json.loads(result.stdout)
which={mutation!r}
if which=="empty": sys.exit(0)
if which=="second": print(json.dumps(answer))
if which=="task": answer["job_id_sha256"]="0"*64
if which=="shape": answer["other"]="x"
if which=="base": answer["previous_build_sha256"]=None
if which=="side": answer["program_sha256"]="a"*64
if which=="post": (Path(os.environ["OUT"])/"changes.json").unlink()
if which=="count": answer["summary"]["total"]+=1
if which=="report": (Path(os.environ["OUT"])/"report.json").write_text("{{}}")
print(json.dumps(answer),end="" if which=="truncated" else "\\n")
sys.exit(int(which=="process"))
""")
    wrapper.chmod(0o700)
    env.update(PIXELAUDIT_BIN=str(wrapper), PIXELAUDIT_SHA256=signature(wrapper))
    assert dispatch(env, 2, 1).exists()


@pytest.mark.parametrize("fault", ["truncated", "missing", "linked", "data_link", "tampered_extra"])
def test_reference_files_checked_before_candidate(orders, fault):
    """Keep run.json byte-identical. Do not launch on a known-bad fixed reference."""
    root, good = orders
    ref = root / ("reference-" + fault)
    shutil.copytree(root / "ref", ref)
    stages = load(ref / "run.json")["cases"][0]["stages"]
    attachment = ref / stages["model_input" if fault != "tampered_extra" else "decoded"]["file"]
    if fault == "data_link":
        shutil.rmtree(ref / "data")
        (ref / "data").symlink_to(root / "ref/data", target_is_directory=True)
    elif fault in ("linked", "missing"):
        attachment.unlink()
        if fault == "linked":
            attachment.symlink_to(root / "ref" / attachment.relative_to(ref))
    else:
        original = attachment.read_bytes()
        attachment.write_bytes(
            original[:-1] if fault == "truncated" else original[:-1] + bytes([original[-1] ^ 1])
        )
    env = environment(root, "fixed-" + fault, good, root / "resolved")
    env["FIXED_REF"] = str(ref)
    assert signature(ref / "run.json") == env["REF_SHA256"]
    assert not dispatch(env, 2, 0).exists()
    assert not Path(env["OUT"]).exists()
