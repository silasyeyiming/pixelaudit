"""Run the example wrapper against actual live CPU captures and the selected CLI."""

import json
import os
import shutil
import subprocess
import sys
import zipfile

import pytest
from test_protocol import BIN, ROOT, load, sha

REVISION = "a1234bcd" * 5
SECRET = "PRIVATE_GATE_TEST_923"
JSON_RECORDS = {
    f"{folder}/{file}.json" for folder in ("baseline", "verified") for file in ("report", "build")
} | {"verified/changes.json"}


@pytest.fixture
def checkout(tmp_path):
    # Substitute small live Python producers for the optional C++ build dependency.
    # The two CLI runs and their hashes, challenges, reports and changes are real.
    folder = tmp_path / SECRET
    examples = folder / "examples"
    examples.mkdir(parents=True)
    for name in ["ci.sh", "archive.py", "reference.py", "reference.json", "candidate.json"]:
        shutil.copy2(ROOT / "examples" / name, examples)
    shutil.copytree(ROOT / "adapters/python", folder / "adapters/python")
    script = examples / "build.sh"
    script.write_text("""#!/usr/bin/env bash
set -eu
echo PRIVATE_GATE_TEST_923 >&2
if [[ $1 = */before ]]; then
    side=before
else
    side=current
fi
printf '#!/usr/bin/env python3\nside = "%s"\n' "$side" > "$1"
cat "$(dirname "$0")/producer.py" >> "$1"
chmod +x "$1"
""")
    script.chmod(0o755)
    (examples / "producer.py").write_text("""import sys, os, numpy as np
from PIL import Image
from pixelaudit_capture import Live
print("PRIVATE_GATE_TEST_923", file=sys.stderr)
mode=os.environ["FIXTURE"]
if (mode=="error" and side=="current") or (mode=="control_error" and side=="before"):
    raise SystemExit(8)
j=Live()
rgb=np.array(Image.open(j.input).convert("RGB"))
x=rgb.transpose((2,0,1))[None].astype(np.float32)/255
if mode=="small" and side=="current": x[0,0,0,0]+=np.float32(5e-7)
flip=mode!="control_pass" and (side=="before" or mode=="diff")
j.tensor(x[:,::-1].copy() if flip else x)
""")
    return folder


def run_ci(folder, fixture="pass", *, keep=False, binary=BIN, output="job"):
    dest = folder / output
    env = {
        **os.environ,
        "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
        "PYTHONPATH": str(folder / "adapters/python"),
        "GITHUB_ACTIONS": "true",
        "GITHUB_SHA": REVISION,
        "GITHUB_RUN_ID": "6789",
        "GITHUB_RUN_ATTEMPT": "3",
        "PIXELAUDIT_BIN": str(binary),
        "FIXTURE": fixture,
        "GITHUB_STEP_SUMMARY": str(folder / "step.md"),
        "GITHUB_OUTPUT": str(folder / "outputs"),
        "PIXELAUDIT_KEEP_FAILURE_REPORT": "1" if keep else "0",
    }
    if binary is None:
        del env["PIXELAUDIT_BIN"]
    proc = subprocess.run(
        [folder / "examples/ci.sh", dest], env=env, capture_output=True, timeout=45
    )
    return proc, dest


def check_summary(job, proc, rc, control, current, archive):
    assert proc.returncode == rc
    assert (job / "summary.json").is_file()
    data = load(job / "summary.json")
    assert data["exit_code"] == rc
    assert data["negative_control"]["status"] == control
    assert data["current"]["status"] == current
    assert data["archive"] == archive
    assert data["tested_revision"] == REVISION
    if control == "DIFF":
        assert data["negative_control"]["exit_code"] == 1
    if current == "NOT_RUN":
        assert data["current"]["exit_code"] is None
    else:
        assert data["current"]["exit_code"] == rc
    step = (job.parent / "step.md").read_bytes()
    assert current.encode() in step and current.encode() in proc.stdout
    public = b" ".join([step, proc.stdout, proc.stderr, (job / "summary.json").read_bytes()])
    for secret in [
        SECRET.encode(),
        str(job).encode(),
        b"Traceback",
        b"model_input",
        b".png",
        b"pixelaudit ci ",
        b"probe color",
    ]:
        assert secret not in public
    output = job.parent / "outputs"
    published = output.read_text() if output.exists() else ""
    assert ("archive_ready=true" in published) == (archive == "created")
    assert (job / "reports.zip").is_file() == (archive == "created")
    return data


def test_success_separates_cli_from_tested_source(checkout):
    proc, job = run_ci(checkout)
    summary = check_summary(job, proc, 0, "DIFF", "PASS", "created")
    assert summary["tool_sha256"] == sha(BIN.read_bytes())
    with zipfile.ZipFile(job / "reports.zip") as z:
        assert len(z.namelist()) == 9
        assert JSON_RECORDS <= set(z.namelist())
        for path in z.namelist():
            assert SECRET.encode() not in z.read(path)


def test_tolerated_nonzero_residual_is_still_a_pass(checkout):
    proc, job = run_ci(checkout, "small")
    report = load(job / "verified/report.json")
    values = report["cases"][0]["stages"]["model_input"]["metrics"]
    assert 0 < values["max_abs"] <= 1e-6 and values["different_pixels"] == 0
    assert values["max_at_xyc"] == [0, 0, 0]
    assert report["status"] == "PASS"
    check_summary(job, proc, 0, "DIFF", "PASS", "created")
    with zipfile.ZipFile(job / "reports.zip") as bundle:
        assert len(bundle.namelist()) == 9


@pytest.mark.parametrize("source_tree", [True, False])
def test_default_tool_digest_identifies_the_binary(checkout, source_tree):
    if source_tree:
        shutil.copy2(ROOT / "pixelaudit", checkout / "pixelaudit")
        shutil.copy2(ROOT / "Cargo.toml", checkout / "Cargo.toml")
        exe = checkout / "target/release/pixelaudit"
        exe.parent.mkdir(parents=True)
    else:
        exe = checkout / "pixelaudit"
    shutil.copy2(BIN, exe)
    proc, job = run_ci(checkout, binary=None)
    summary = check_summary(job, proc, 0, "DIFF", "PASS", "created")
    assert summary["tool_sha256"] == sha(exe.read_bytes())


@pytest.mark.parametrize("keep", [False, True])
def test_current_diff_requires_opt_in(checkout, keep):
    proc, job = run_ci(checkout, "diff", keep=keep)
    check_summary(job, proc, 1, "DIFF", "DIFF", "created" if keep else "skipped")
    if keep:
        with zipfile.ZipFile(job / "reports.zip") as z:
            assert set(z.namelist()) == JSON_RECORDS
            for path in JSON_RECORDS:
                raw = z.read(path)
                assert raw == (job / path).read_bytes()
                assert SECRET.encode() not in raw
                assert not any(
                    term in raw for term in (b'"pixels"', b'"points"', b'".png"', b'"command"')
                )
            assert json.loads(z.read("verified/changes.json"))["cases"][0]["change"] == "persistent"


@pytest.mark.parametrize(
    ("fixture", "control", "current"),
    [
        ("control_pass", "UNEXPECTED_PASS", "NOT_RUN"),
        ("control_error", "ERROR", "NOT_RUN"),
        ("error", "DIFF", "ERROR"),
    ],
)
def test_broken_control_or_missing_current_does_not_publish(checkout, fixture, control, current):
    proc, job = run_ci(checkout, fixture, keep=True)
    check_summary(job, proc, 2, control, current, "skipped")
    assert not (job / "verified").exists()
    if current != "NOT_RUN":
        assert b"PASS" not in proc.stdout


def test_inconsistent_failed_evidence_cannot_hide_real_exit(checkout):
    wrapper = checkout / "runner"
    wrapper.write_text(f"""#!/usr/bin/env python3
import subprocess,sys,pathlib
a=sys.argv[1:]
rc=subprocess.call([{str(BIN)!r},*a])
if a[0]=="ci" and "--previous" in a:
    d=pathlib.Path(a[a.index("--out")+1])
    (d/"changes.json").write_text("PRIVATE_GATE_TEST_923")
sys.exit(rc)
""")
    wrapper.chmod(0o755)
    proc, job = run_ci(checkout, "diff", binary=wrapper, keep=True)
    check_summary(job, proc, 1, "DIFF", "UNVERIFIED", "rejected")


def test_opt_in_actions_upload_survives_a_verified_diff():
    text = (ROOT / ".github/workflows/pixelaudit.yml").read_text()
    assert "PIXELAUDIT_KEEP_FAILURE_REPORT" in text
    assert "default: false" in text
    assert "steps.check.outputs.archive_ready == 'true'" in text
    assert "!cancelled()" in text and "github.event_name == 'workflow_dispatch'" in text
    assert "path: ${{ runner.temp }}/pa-job/reports.zip" in text


def test_verified_pair_rejects_incomplete_mixed_and_private_members(checkout):
    from examples.archive import main

    proc, job = run_ci(checkout, "diff")
    check_summary(job, proc, 1, "DIFF", "DIFF", "skipped")
    anchor = main(job, control=True)
    options = dict(revision=REVISION, run_id="6789.3", anchor=anchor, diff=True, retain=True)

    def refused(**overrides):
        with pytest.raises((ValueError, FileNotFoundError)):
            main(job, **(options | overrides))
        assert not (job / "reports.zip").exists()

    refused(anchor="0" * 64)
    refused(revision="c" * 40)
    refused(run_id="6789.4")
    extra = job / "baseline/changes.json"
    extra.write_text("{}")
    refused()
    extra.unlink()
    for name in [
        "verified/build.json",
        "verified/changes.json",
        "verified/analysis.json",
        "verified/index.html",
        "verified.stdout.json",
        "reference/data/0000-model_input.npy",
    ]:
        target = job / name
        data = target.read_bytes()
        target.unlink()
        refused()
        unrelated = job / "unrelated"
        unrelated.write_bytes(data)
        target.symlink_to(unrelated)
        refused()
        target.unlink()
        unrelated.unlink()
        target.write_bytes(data)
    target = job / "verified/build.json"
    raw = target.read_bytes()
    for field in [b'"command":"PRIVATE_GATE_TEST_923",', b'"format":"pixelaudit.build/1",']:
        target.write_bytes(b"{" + field + raw[1:])
        refused()
    target.write_bytes(raw)
    main(job, **options)
    assert (job / "reports.zip").is_file()


def test_external_html_data_not_covered_by_report_hash_is_rejected(checkout):
    from examples.archive import main

    proc, job = run_ci(checkout)
    check_summary(job, proc, 0, "DIFF", "PASS", "created")
    (job / "reports.zip").unlink()
    html = job / "verified/index.html"
    prefix = b'<script id="payload" type="application/json">'
    before, data = html.read_bytes().split(prefix)
    raw, after = data.split(b"</script>", 1)
    payload = json.loads(raw)
    payload[0]["preview"]["command"] = "/private/PRIVATE_GATE_TEST_923"
    html.write_bytes(before + prefix + json.dumps(payload).encode() + b"</script>" + after)
    with pytest.raises(ValueError):
        main(job)
    assert not (job / "reports.zip").exists()


@pytest.mark.parametrize(
    "corruption", ["nested_mae", "stale_regions", "both_context", "both_environment"]
)
def test_archive_checks_spatial_evidence_and_both_html_payloads(checkout, corruption):
    from PIL import Image

    from examples.archive import main

    proc, job = run_ci(checkout)
    check_summary(job, proc, 0, "DIFF", "PASS", "created")
    (job / "reports.zip").unlink()
    if corruption.startswith("both_"):
        for folder in ["baseline", "verified"]:
            html = job / folder / "index.html"
            prefix = b'<script id="payload" type="application/json">'
            before, data = html.read_bytes().split(prefix)
            raw, after = data.split(b"</script>", 1)
            payload = json.loads(raw)
            if corruption == "both_context":
                ctx = next(iter(payload[0]["preview"]["context"].values()))
                ctx["pixels"] = SECRET
            else:
                payload[0]["environment"] = [SECRET]
            html.write_bytes(before + prefix + json.dumps(payload).encode() + b"</script>" + after)
    else:
        target = job / "verified/analysis.json"
        data = load(target)
        stage = next(iter(data["cases"].values()))["model_input"]
        if corruption == "nested_mae":
            with Image.open(job / "images/chart.png") as chart:
                stage["row_mae"] = [list(chart.getpixel((x, 0))) for x in range(chart.width)]
        else:
            stale = load(job / "baseline/analysis.json")
            stage.update(next(iter(stale["cases"].values()))["model_input"])
        target.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        main(job)
    assert not (job / "reports.zip").exists()
