"""Shared callers for the public answer/2 conformance tests."""

import json
import shutil

from test_live import LOCAL
from test_protocol import invoke, load, sha, validate

FILES = ("--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c")
FRESH = ("recheck", "--previous-run", "prior", *FILES)
SAVED = ("recheck", "--previous", "old/report.json", *FILES)
HISTORY = ("--previous", "audit/previous.json")
SECRET = "sensitive55-"


def save_prior(pair):
    pair.prepare()
    shutil.copytree(pair.root / "c", pair.root / "prior")
    pair.runs["c"]["run_id"] = SECRET + "new"


def answer(root, rc, *args, output="audit", env=LOCAL, error=False, flag="--answer=2"):
    reading = args[0] == "inspect"
    destination = () if reading else ("-o", output)
    proc = invoke(rc, *args, flag, *destination, cwd=root, env=env)
    assert proc.stdout.endswith(b"\n") and proc.stdout.count(b"\n") == 1
    if "--all" not in args and "--sample" not in args:
        assert len(proc.stdout) <= 8192
    for private in [str(root), SECRET, "data/", ".npy", "ignored child stdout", "secret name"]:
        assert private.encode() not in proc.stdout + proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["format"] == "pixelaudit.answer/2"
    assert doc["exit_code"] == rc
    assert doc["redacted"] is True
    validate("answer-v2", doc)
    if error:
        assert rc == 2 and doc["status"] == "ERROR" and doc["next_step"]
        assert not {
            "decision",
            "changes",
            "summary",
            "focus",
            "report_sha256",
            "evidence_sha256",
            "previous_sha256",
            "review_sha256",
            "changes_sha256",
        }.intersection(doc)
        return doc
    assert doc["command"] == args[0]
    assert doc["status"] == ("PASS", "DIFF", "INCOMPLETE")[rc]
    if rc:
        assert doc["decision"] == "HOLD"
    assert doc["checks"]["build"] == "NOT_VERIFIED"
    assert doc["checks"]["within_side_continuity"] == "NOT_CHECKED"
    if reading:
        assert doc["read_status"] == "OK" and doc["captures_rechecked"] is False
        assert doc["checks"]["archive"] == "VERIFIED"
        assert doc["expectation"] == ("MATCH" if "--expect" in args else "NOT_PROVIDED")
    else:
        assert doc["checks"]["archive"] == "NOT_RUN"
        directory = root / output
        if args[0] == "pair":
            directory /= "report"
        assert not any((directory / name).exists() for name in ("index.html", "PixelAudit.md"))
        members = ["report", "review", "evidence"]
        if args[0] == "recheck":
            members += ["previous", "changes"]
        for name in members:
            assert doc[name + "_sha256"] == sha((directory / (name + ".json")).read_bytes())
        review = load(directory / "review.json")
        assert review["evidence_sha256"] == doc["evidence_sha256"]
        assert review["summary"] == doc["summary"]
        evidence = load(directory / "evidence.json")
        assert evidence["format"] == "pixelaudit.evidence/2"
        validate("evidence-v2", evidence)
    return doc


def sample(root, rc, n=1, *args, directory="audit"):
    doc = answer(root, rc, "inspect", directory, "--sample", n, *args)
    (row,) = doc["focus"]["items"]
    assert row["sample"] == n
    return row


def unavailable(metrics, reason):
    assert metrics["nonzero_reason"] == reason
    for key in (
        "nonzero_elements",
        "over_tolerance_elements",
        "over_tolerance_pixels",
        "max_abs",
        "max_at_xyc",
        "first_over_xyc",
    ):
        assert metrics[key] is None
