"""Inspect reviewed evidence and verify exported selections without rerunning the products."""

import pytest
from test_policy_inputs import audit
from test_production_jpeg import batch, jpeg
from test_production_types import fixture
from test_protocol import Pair, invoke, load, sha, write

from examples.verify_handoff import verify
from integration.public.assertions import views


@pytest.mark.parametrize("dtype", ["<f2", "|i1", "jpeg"])
@pytest.mark.parametrize("fault", ["physical", "logical"])
def test_review_binding(tmp_path, dtype, fault):
    more = ()
    if dtype == "jpeg":
        p = Pair(tmp_path, size=(17, 11))
        data = jpeg(True, 8)
        path = batch(p, data)
        if fault == "logical":
            p.suite["cases"][0]["jpeg"]["exif_orientation"] = 7
            p.prepare()
        else:
            path.write_bytes(data[:-1])
        args = ("--originals", "originals")
        code = 2
    else:
        q = {"scale": 0.03125, "zero_point": 127} if dtype == "|i1" else None
        p = fixture(tmp_path, dtype, quantization=q)
        if q and fault == "logical":
            del p.item("c")["stages"]["model_input"]["quantization"]
            code = 2
        elif q:
            p.item("c")["stages"]["model_input"]["quantization"] = dict(q, zero_point=125)
            code = 1
        else:
            p.put("c", "model_input", p.tensor(-3).astype(dtype))
            code = 1
        p.prepare()
        args = ()
    command = (
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        *args,
    )
    out = tmp_path / "web"
    invoke(code, *command, "--explain", "-o", out, *more, cwd=tmp_path)
    brief = tmp_path / "selection.json"
    write(brief, views(out / "index.html")[0]["agent"])
    assert verify(brief, out)["binding"] == "MATCH"
    packet = tmp_path / "packet"
    invoke(code, *command, "--explain", "--handoff", "-o", packet, cwd=tmp_path)
    instructions = (packet / "PixelAudit.md").read_text()
    assert "--json=2" in instructions
    if dtype == "jpeg":
        assert "JPEG" in instructions and "EXIF 方向" in instructions
    else:
        assert dtype in instructions and "FP16" in instructions
        if q:
            assert (
                "量化" in instructions and ("MISSING" if code == 2 else "MISMATCH") in instructions
            )
    digest = sha((packet / "review.json").read_bytes())
    invoke(code, "inspect", packet, "--all", "--expect", digest, "--json=2")
    e = out / "evidence.json"
    value = load(e)
    if dtype == "jpeg":
        value["cases"][0]["source_wh"] = [11, 17]
    else:
        obj = value["cases"][0]["current"]["model_input"]["cand"]
        if dtype == "|i1":
            obj["quantization"] = dict(q, zero_point=3)
        else:
            obj["dtype"] = "<f4"
    reviewer = load(out / "review.json")
    reviewer["evidence_sha256"] = write(e, value)
    write(out / "review.json", reviewer)
    with pytest.raises((KeyError, ValueError)):
        verify(brief, out)
    assert b"EVIDENCE_MISMATCH" in invoke(2, "inspect", out).stderr


def test_unchanged_reference_cannot_claim_different_quantization(tmp_path):
    q = {"scale": 0.03125, "zero_point": -1}
    p = fixture(tmp_path, "|i1", quantization=q)
    p.item("r")["stages"]["model_input"]["quantization"] = dict(q, zero_point=0)
    audit(p, 1)
    old = load(p.out / "report.json")
    # A detached predecessor can claim an unchanged run digest. An
    # impossible physical declaration must be detected independently.
    old["cases"][0]["stages"]["model_input"]["quantization"]["ref"]["zero_point"] = 1
    write(tmp_path / "old.json", old)
    p.runs["c"]["run_id"] = "fresh"
    p.prepare()
    msg = invoke(
        2,
        "recheck",
        "--previous",
        "old.json",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "rejected",
        cwd=tmp_path,
    )
    assert b"BASELINE_CHANGED" in msg.stderr and not (tmp_path / "rejected").exists()


@pytest.mark.parametrize("field,value", [("exif_orientation", 4), ("coding", "baseline")])
def test_unread_jpeg_contract_matches_exact_manifest(tmp_path, field, value):
    """No original photo was requested, so only the hashed suite can prove the assertion."""
    p = Pair(tmp_path, size=(17, 11))
    batch(p, jpeg(True, 8))
    out = tmp_path / "out"
    args = ("--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c")
    invoke(0, "compare", *args, "--json=2", "-o", out, cwd=tmp_path)
    report = load(out / "report.json")
    assert "originals" not in report
    review = load(out / "review.json")
    e = load(out / "evidence.json")
    for doc in (report, review):
        assert doc["cases"][0]["jpeg"][field] != value
        doc["cases"][0]["jpeg"][field] = value
    new = write(out / "report.json", report)
    for obj in (review, e["current"]):
        obj["report_sha256"] = new
    for name in ("attachments", "explain"):
        path = out / (name + ".json")
        payload = load(path)
        payload["report_sha256"] = new
        digest = write(path, payload)
        for obj in (review, e["current"]):
            obj[name + "_sha256"] = digest
    review["evidence_sha256"] = write(out / "evidence.json", e)
    pin = write(out / "review.json", review)
    result = invoke(2, "inspect", out, "--json=2", "--all", "--expect", pin)
    assert b"EVIDENCE_MISMATCH" in result.stdout


def test_integer_scale_keeps_exact_binary64_contract(tmp_path):
    q = {"scale": 10**16, "zero_point": 0}
    p = fixture(tmp_path, "|i1", quantization=q)
    audit(p, 0)
    brief = tmp_path / "copy.json"
    write(brief, views(p.out / "index.html")[0]["agent"])
    assert verify(brief, p.out)["binding"] == "MATCH"
