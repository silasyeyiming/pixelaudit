"""A new input contract requires the authenticated declaration supplement."""

import json
import shutil

import pytest
from test_policy_inputs import audit, config
from test_protocol import Pair, invoke, load, sha, write

from examples.verify_handoff import verify


def sample(root):
    p = Pair(root)
    config(p, "NHWC")
    p.put("r", "model_input", p.tensor(-2).transpose(0, 2, 3, 1), layout="NHWC")
    p.put("c", "model_input", p.tensor(2).transpose(0, 2, 3, 1), layout="NHWC")
    return p


def test_web_copy_checks_the_bound_policy_and_evidence(tmp_path):
    from integration.public.assertions import views

    p = sample(tmp_path)
    audit(p, 1)
    brief = tmp_path / "copy.json"
    write(brief, views(p.out / "index.html")[0]["agent"])
    assert verify(brief, p.out)["binding"] == "MATCH"
    evidence = p.out / "evidence.json"
    packet = load(evidence)
    packet["current"]["sources"]["policy_sha256"] = "a" * 64
    digest = write(evidence, packet)
    with pytest.raises(ValueError):
        verify(brief, p.out)
    review = load(p.out / "review.json")
    review["evidence_sha256"] = digest
    write(p.out / "review.json", review)
    with pytest.raises(ValueError):
        verify(brief, p.out)
    evidence.unlink()
    with pytest.raises((OSError, ValueError)):
        verify(brief, p.out)


def check_receiver(folder, rc, mode):
    brief = (folder / "PixelAudit.md").read_text()
    assert "--agent" not in brief and "checks.archive=VERIFIED" in brief
    assert "NHWC" in brief and "[-3.0,3.0]" in brief
    pin = sha((folder / "review.json").read_bytes())
    assert load(folder / "review.json")["evidence_sha256"] == sha(
        (folder / "evidence.json").read_bytes()
    )
    line = next(text for text in brief.splitlines() if text.startswith("`pixelaudit inspect "))
    argv = line.strip("`").split()[1:]
    assert "--json=2" in argv
    argv[argv.index("SHA256")] = pin
    raw = invoke(rc, *argv, cwd=folder)
    doc = json.loads(raw.stdout)
    assert doc["operation_status"] == doc["read_status"] == "OK"
    assert doc["checks"]["archive"] == "VERIFIED"
    assert doc["checks"]["history"] == mode
    assert doc["brief_status"] == doc["expectation"] == "MATCH"
    assert not (folder / "index.html").exists() and not (folder / "analysis.json").exists()


def test_portable_packet_has_runnable_instructions_and_cannot_be_stripped(tmp_path):
    p = sample(tmp_path)
    audit(p, 1, more=("--handoff",))
    old = p.out
    check_receiver(old, 1, "NONE")
    shutil.copytree(tmp_path / "c", tmp_path / "snapshot")
    p.runs["c"]["run_id"] = "repair"
    p.put("c", "model_input", p.tensor(-2).transpose(0, 2, 3, 1), layout="NHWC")
    audit(p, 0, previous=old / "report.json", more=("--handoff",))
    check_receiver(p.out, 0, "REPORT_ONLY")
    audit(p, 0, previous_run="snapshot", more=("--handoff",))
    check_receiver(p.out, 0, "RECOMPUTED")
    # Removing the file and its digest together must still fail even for the human route.
    (old / "evidence.json").unlink()
    review = load(old / "review.json")
    del review["evidence_sha256"]
    write(old / "review.json", review)
    assert b"EVIDENCE_MISMATCH" in invoke(2, "inspect", old).stderr
