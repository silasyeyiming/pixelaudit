"""Independently relink the outer archive while retaining contradictory source identities."""

import base64
import json
import shutil

import pytest
from test_policy_inputs import config
from test_protocol import Pair, invoke, load, sha, validate, write

from examples.verify_handoff import verify
from integration.public.assertions import views

ARGS = ("--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c")
PRIVATE = "PrivateCanaryIdentity77"


def make(root, extended=True):
    # Physical order deliberately disagrees with report order.
    p = Pair(root, ids=("z", "a"))
    p.suite["suite_id"] = PRIVATE + "Suite"
    p.policy["policy_id"] = PRIVATE + "Policy"
    if extended:
        config(p, "NHWC")
        for side, x in [("r", -2), ("c", -1.875)]:
            p.put(side, "model_input", p.tensor(x).transpose(0, 2, 3, 1), layout="NHWC")
    p.prepare()
    path = root / "policy.json"
    path.write_bytes(b" \n" + path.read_bytes() + b"\t\n")
    return p


def assert_private(output, docs):
    assert PRIVATE.encode() not in output
    assert b"input_documents" not in output
    assert all(text.encode() not in output for text in docs.values())


@pytest.mark.parametrize("large", [False, True])
def test_exact_local_inputs_are_absent_from_queries_and_pages(tmp_path, large):
    pair = make(tmp_path)
    if large:
        pair.policy["model_input"]["value_range"] = [-(10**16), 10**16]
        pair.prepare()
    page = tmp_path / "web"
    invoke(0, "compare", *ARGS, "--explain", "-o", page, cwd=tmp_path)
    packet = load(page / "evidence.json")
    validate("evidence-v2", packet)
    docs = packet["input_documents"]
    assert [row["suite"] for row in packet["cases"]] == [1, 0]
    report = load(page / "report.json")
    for name in ("suite", "policy"):
        raw = (tmp_path / (name + ".json")).read_bytes()
        assert base64.b64decode(docs[name + "_base64"], validate=True) == raw
        assert report[name + "_sha256"] == sha(raw)
    html = (page / "index.html").read_bytes()
    assert all(text.encode() not in html for text in docs.values())
    brief = tmp_path / "copy.json"
    write(brief, views(page / "index.html")[0]["agent"])
    assert verify(brief, page)["binding"] == "MATCH"
    pin = sha((page / "review.json").read_bytes())
    for args in [
        ("preflight", "compare", *ARGS),
        ("compare", *ARGS, "-o", "other"),
        ("inspect", page, "--all"),
        ("inspect", page, "--sample", "2", "--expect", pin),
    ]:
        result = invoke(0, *args, "--json=2", cwd=tmp_path)
        assert_private(result.stdout + result.stderr, docs)
        validate("json-v2", json.loads(result.stdout))
    packet = tmp_path / "packet"
    result = invoke(0, "compare", *ARGS, "--handoff", "-o", packet, cwd=tmp_path)
    assert_private(result.stdout + result.stderr, docs)
    assert_private((packet / "PixelAudit.md").read_bytes(), docs)
    assert load(packet / "evidence.json")["input_documents"] == docs


@pytest.mark.parametrize(
    "fault",
    [
        "range",
        "rename",
        "suite_row",
        "source_wh",
        "policy_bytes",
        "suite_bytes",
        "invalid_base64",
        "extra",
        "missing",
    ],
)
def test_relinked_archive_still_requires_exact_input_identities(tmp_path, fault):
    make(tmp_path)
    out = tmp_path / "out"
    invoke(0, "compare", *ARGS, "--explain", "-o", out, cwd=tmp_path)
    brief = tmp_path / "copy.json"
    write(brief, views(out / "index.html")[0]["agent"])
    report = load(out / "report.json")
    review = load(out / "review.json")
    packet = load(out / "evidence.json")
    original_pin = sha((out / "review.json").read_bytes())
    docs = packet["input_documents"]
    if fault == "range":
        report["policy"]["model_input"]["value_range"] = [-4, 3]
    elif fault == "rename":
        report["policy"]["policy_id"] = "another"
    elif fault == "suite_row":
        for row in packet["cases"]:
            row["suite"] = 1 - row["suite"]
    elif fault == "source_wh":
        packet["cases"][0]["source_wh"] = [8192, 8192]
    elif fault in ("policy_bytes", "suite_bytes"):
        key = fault.split("_")[0] + "_base64"
        docs[key] = base64.b64encode(base64.b64decode(docs[key]) + b" ").decode()
    elif fault == "invalid_base64":
        docs["policy_base64"] += "!"
    elif fault == "extra":
        docs["untrusted_path"] = "/" + PRIVATE
    else:
        del packet["input_documents"]
    if fault in ("range", "rename"):
        old = review["report_sha256"]
        new = write(out / "report.json", report)
        assert old != new
        for obj in (review, packet["current"]):
            obj["report_sha256"] = new
        for name in ("attachments", "explain"):
            path = out / (name + ".json")
            value = load(path)
            assert value["report_sha256"] == old
            value["report_sha256"] = new
            digest = write(path, value)
            for obj in (review, packet["current"]):
                obj[name + "_sha256"] = digest
    review["evidence_sha256"] = write(out / "evidence.json", packet)
    replacement = write(out / "review.json", review)
    for pin, reason in [(original_pin, "EXPECT_MISMATCH"), (replacement, "EVIDENCE_MISMATCH")]:
        result = invoke(2, "inspect", out, "--expect", pin, "--all", "--json=2")
        obj = json.loads(result.stdout)
        assert obj["read_status"] == "ERROR" and obj["error"]["reason"] == reason
        assert_private(result.stdout + result.stderr, docs)
    if fault not in ("range", "rename"):
        with pytest.raises((KeyError, ValueError)):
            verify(brief, out)


def test_legacy_packet_unchanged_and_extended_history_bound(tmp_path):
    p = make(tmp_path, extended=False)
    invoke(0, "compare", *ARGS, "--json=2", "-o", "old", cwd=tmp_path)
    assert "input_documents" not in load(tmp_path / "old/evidence.json")
    config(p, "NCHW")
    p.prepare()
    shutil.copytree(tmp_path / "c", tmp_path / "previous")
    p.runs["c"]["run_id"] = "changed"
    p.prepare()
    invoke(
        0, "recheck", *ARGS, "--previous-run", "previous", "--json=2", "-o", "fixed", cwd=tmp_path
    )
    doc = load(tmp_path / "fixed/evidence.json")
    assert doc["history"]["mode"] == "RECOMPUTED"
    result = invoke(
        0,
        "inspect",
        "fixed",
        "--previous",
        "fixed/previous.json",
        "--json=2",
        "--all",
        cwd=tmp_path,
    )
    assert_private(result.stdout, doc["input_documents"])
    assert json.loads(result.stdout)["checks"]["history"] == "RECOMPUTED"


def test_contract_packet_budget_is_fail_closed(tmp_path):
    make(tmp_path)
    path = tmp_path / "policy.json"
    path.write_bytes(path.read_bytes() + b" " * (6 << 20))
    result = invoke(2, "compare", *ARGS, "--json=2", "-o", "too-large", cwd=tmp_path)
    assert json.loads(result.stdout)["operation_status"] == "ERROR"
    assert not (tmp_path / "too-large").exists()
