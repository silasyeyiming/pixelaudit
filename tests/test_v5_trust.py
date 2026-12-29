"""Public CLI regressions. Tiny local records keep the V4 archive out of the test suite."""

import os
import subprocess
from copy import deepcopy

import numpy as np
import pytest
from test_protocol import Pair

from integration.public.assertions import (
    BIN,
    SECRET,
    agent,
    batch_args,
    clean,
    counts,
    exported,
    invoke,
    parse,
    sha,
    views,
)

STAGES = ("decoded", "resized", "letterbox", "model_input")


def run(pair, status, *, label="batch", sample=None, prev=None):
    root = pair.root
    out = root / label
    pair.prepare()
    brief = agent(
        root,
        "recheck" if prev else "compare",
        status,
        *batch_args(root, prev),
        "--out",
        out,
        *(("--sample", sample) if sample is not None else ()),
    )
    raw = (out / "report.json").read_bytes()
    report = parse(raw)
    assert report["status"] == brief["status"] and brief["report_sha256"] == sha(raw)
    (view,) = views(out / "index.html")
    assert exported(view) == raw
    if sample is None:
        assert brief == view["agent"]
    else:
        patch = view["handoffs"][sample - 1]
        assert set(patch) == {"selected_sample", "cases", "omitted_cases"}
        assert "selected_sample" not in view["agent"]
        assert brief == view["agent"] | patch
        assert brief["selected_sample"] == sample
        (item,) = brief["cases"]
        assert item["sample"] == sample
        original = report["cases"][sample - 1]
        assert {k: item[k] for k in original if k != "id"} == {
            k: v for k, v in original.items() if k != "id"
        }
    return brief, report, view


def mixed(root):
    p = Pair(root, ids=tuple(f"{SECRET}-{i}" for i in range(1, 6)))
    # Only the candidate reads a different original in sample four. Give
    # each of its attachments its own file, so damage cannot affect a peer.
    p.item(index=3)["source_sha256"] = sha(b"different image")
    for k in STAGES:
        p.put("c", k, p.tensor(0.75) if k == "model_input" else p.image(48), index=3)
    p.put("c", "model_input", p.tensor(0.25), index=1)
    p.put("c", "letterbox", p.image(4), index=1)
    del p.item(index=2)["stages"]["decoded"]
    del p.item(index=4)["stages"]["decoded"]
    p.put("c", "model_input", p.tensor(0.125), index=4)
    p.runs["c"]["cases"].reverse()
    return p


def test_selected_record_uses_report_number_and_keeps_batch_scope(tmp_path):
    p = mixed(tmp_path)
    batch, report, view = run(p, "INCOMPLETE")
    assert batch["summary"] == counts(5, 1, 3, 2, 2, 1)
    assert len(batch["cases"]) == 3 and batch["omitted_cases"] == 1
    assert batch["error_counts"] == {"MISSING": 2, "SOURCE_MISMATCH": 1, "VALUE": 2}
    assert len(view["handoffs"]) == 5
    for i in (4, 1, 5):
        brief, selected, document = run(p, "INCOMPLETE", label=f"select-{i}", sample=i)
        assert selected == report and document["agent"] == batch
        assert brief["omitted_cases"] == (4 if i == 1 else 3)
        assert brief["error_counts"] == batch["error_counts"]
        item = brief["cases"][0]
        assert item["status"] == {1: "PASS", 4: "INCOMPLETE", 5: "INCOMPLETE"}[i]
        if i == 4:
            assert item["errors"] == ["SOURCE_MISMATCH"]
            assert item["focus"] == {} and item["first_diff"] is None
        if i == 5:
            assert item["first_diff"] == "model_input" and item["final_input"] == "DIFF"
            assert item["checks"]["decoded"]["cand"] == dict(state="ABSENT", reason="NOT_DECLARED")
            assert item["checks"]["model_input"]["numeric"] == "DIFF"


@pytest.mark.parametrize("number", [0, 6])
def test_invalid_selection_never_publishes(tmp_path, number):
    p = mixed(tmp_path)
    p.prepare()
    out = tmp_path / "unpublished"
    agent(
        tmp_path,
        "compare",
        "ERROR",
        *batch_args(tmp_path),
        "--sample",
        number,
        "-o",
        out,
        error="INVALID_ARGUMENT",
    )
    assert not out.exists()


@pytest.mark.parametrize("damage", [False, True])
def test_same_attachment_integrity_checks_even_when_source_differs(tmp_path, damage):
    p = mixed(tmp_path)
    files = p.item(index=1)["stages"]  # reversed candidate manifest, id #4
    if damage:
        for spec in files.values():
            path = tmp_path / "c" / spec["file"]
            raw = bytearray(path.read_bytes())
            raw[-4] ^= 1
            path.write_bytes(raw)
    brief, report, _ = run(p, "INCOMPLETE")
    isolated = report["cases"][3]
    assert isolated["errors"] == ["SOURCE_MISMATCH"]
    assert all(d["metrics"] is None for d in isolated["stages"].values())
    ledger = parse((tmp_path / "batch" / "attachments.json").read_bytes())
    assert ledger["report_sha256"] == brief["report_sha256"]
    clean(ledger)
    stats = brief["attachments"]
    assert (
        stats["declared"],
        stats["verified"],
        stats["failed"],
        stats["unchecked"],
        stats["absent"],
    ) == (38, 34 if damage else 38, 4 if damage else 0, 0, 2)
    # HASH counts files in the ledger but samples in the batch.
    assert stats["reasons"].get("HASH", 0) == 4 * damage
    assert brief["error_counts"].get("HASH", 0) == int(damage)
    selected, _, _ = run(p, "INCOMPLETE", label="selected", sample=4)
    checks = selected["cases"][0]["checks"]
    for stage in STAGES:
        left = stats["by_side"]["ref"][stage]
        right = stats["by_side"]["cand"][stage]
        assert left["declared"] == left["verified"] == 5
        declared = 3 if stage == "decoded" else 5
        assert right["declared"] == declared and right["verified"] == declared - int(damage)
        assert right["failed"] == int(damage) and right["absent"] == 5 - declared
        check = checks[stage]
        assert check["numeric"] == "UNAVAILABLE"
        assert check["ref"] == dict(state="VERIFIED", reason=None)
        assert check["cand"] == (
            dict(state="FAILED", reason="HASH") if damage else dict(state="VERIFIED", reason=None)
        )
        assert "SOURCE_MISMATCH" in check["evidence"]["cand"]


def test_wrong_source_still_audits_file_header_and_absence(tmp_path):
    p = Pair(tmp_path)
    p.item()["source_sha256"] = sha(b"unrelated")
    m = p.item()["stages"]
    # Re-sign individually changed bytes: digest alone would miss both errors.
    for k, arr in [("decoded", p.image().astype("<f4")), ("letterbox", p.image()[:2])]:
        path = tmp_path / "c" / m[k]["file"]
        np.save(path, arr, allow_pickle=False)
        m[k]["sha256"] = sha(path.read_bytes())
    (tmp_path / "c" / m["model_input"]["file"]).unlink()
    del m["resized"]
    brief, _, _ = run(p, "INCOMPLETE")
    checks = brief["cases"][0]["checks"]
    for stage in ("decoded", "letterbox"):
        assert checks[stage]["cand"] == dict(state="FAILED", reason="SCHEMA")
    assert checks["model_input"]["cand"] == dict(state="FAILED", reason="MISSING")
    assert checks["resized"]["cand"] == dict(state="ABSENT", reason="NOT_DECLARED")
    assert brief["attachments"]["failed"] == 3 and brief["attachments"]["absent"] == 1


def test_missing_record_is_not_a_corrupt_file_or_a_skipped_stage(tmp_path):
    p = Pair(tmp_path, ids=("a", "b"))
    p.runs["c"]["cases"].pop()
    del p.item()["stages"]["resized"]
    brief, _, view = run(p, "INCOMPLETE")
    assert brief["errors"] == ["CASE_SET"]
    assert brief["summary"] == counts(2, 1, 1, 0, 0)
    assert brief["attachments"]["declared"] == brief["attachments"]["verified"] == 11
    assert brief["attachments"]["absent"] == 5 and brief["attachments"]["failed"] == 0
    assert brief["error_counts"] == {"CASE_SET": 1}
    for d in brief["cases"][0]["checks"].values():
        assert d["cand"] == dict(state="ABSENT", reason="NO_RECORD")
        assert d["ref"] == dict(state="VERIFIED", reason=None)
    skip = view["handoffs"][0]["cases"][0]["checks"]["resized"]
    assert skip["numeric"] == "SKIP"
    assert skip["ref"] == dict(state="VERIFIED", reason=None)
    assert skip["cand"] == dict(state="ABSENT", reason="NOT_DECLARED")


def test_unselected_stages_still_have_auditable_attachments(tmp_path):
    p = Pair(tmp_path)
    p.policy["mode"] = "input"
    brief, _, _ = run(p, "PASS", sample=1)
    assert brief["attachments"]["verified"] == 8
    for stage in STAGES[:3]:
        check = brief["cases"][0]["checks"][stage]
        assert check["numeric"] == "SKIP"
        assert check["ref"] == check["cand"] == dict(state="VERIFIED", reason=None)


def test_extra_record_is_audited_but_cannot_change_sample_numbering(tmp_path):
    p = Pair(tmp_path)
    extra = deepcopy(p.item())
    extra["id"] = "a-" + SECRET  # sorts before the only suite entry, despite being appended last
    extra["stages"]["decoded"]["sha256"] = sha(b"unrelated")
    p.runs["c"]["cases"].append(extra)
    brief, report, _ = run(p, "INCOMPLETE", sample=1)
    assert brief["errors"] == ["CASE_SET"] and brief["summary"] == counts(1, 1, 0, 0, 0)
    assert report["cases"][0]["id"] == p.ids[0] and brief["cases"][0]["status"] == "PASS"
    assert brief["omitted_cases"] == 0
    raw = (tmp_path / "batch" / "attachments.json").read_bytes()
    assert brief["attachments_sha256"] == sha(raw)
    ledger = parse(raw)
    clean(ledger)
    assert ledger["summary"] == brief["attachments"]
    assert ledger["summary"]["verified"] == 11 and ledger["summary"]["failed"] == 1
    assert len(ledger["cases"]) == 1 and len(ledger["outside_suite"]) == 4
    for entry in ledger["outside_suite"]:
        assert entry["side"] == "cand" and entry["sorted_record"] == 1
        bad = entry["stage"] == "decoded"
        assert entry["attachment"] == (
            dict(state="FAILED", reason="HASH") if bad else dict(state="VERIFIED", reason=None)
        )


@pytest.mark.parametrize("history", [False, True])
def test_selection_is_identical_when_html_is_disabled(tmp_path, history):
    p = mixed(tmp_path) if not history else Pair(tmp_path)
    previous = None
    if history:
        p.put("c", "model_input", p.tensor(0.5))
        p.check(1)
        previous = p.out / "report.json"
        p.runs["c"]["run_id"] = "new"
        p.put("c", "model_input", p.tensor())
    status, sample = ("PASS", 1) if history else ("INCOMPLETE", 4)
    expected, _, _ = run(p, status, sample=sample, prev=previous)
    out = tmp_path / "headless"
    brief = agent(
        tmp_path,
        "recheck" if history else "compare",
        status,
        *batch_args(tmp_path, previous),
        "--sample",
        sample,
        "-o",
        out,
        "--no-html",
    )
    assert brief == expected and not (out / "index.html").exists()
    for f in (
        "report.json",
        "analysis.json",
        "attachments.json",
        *(("changes.json",) if history else ()),
    ):
        assert (out / f).read_bytes() == (tmp_path / "batch" / f).read_bytes()


def test_equal_numbers_are_not_evidence_of_correct_declarations_or_geometry(tmp_path):
    p = Pair(tmp_path, ids=("a", "b"))
    p.item()["stages"]["model_input"]["channels"] = "BGR"
    del p.item(index=1)["geometry"]
    brief, report, _ = run(p, "INCOMPLETE")
    assert report["cases"][0]["status"] == "DIFF" and report["cases"][1]["final_input"] == "PASS"
    a, b = brief["cases"]
    for item, stage in ((a, "model_input"), (b, "letterbox")):
        assert item["stages"][stage]["metrics"]["different_elements"] == 0
        check = item["checks"][stage]
        assert check["numeric"] == "EQUAL"
        for side in ("ref", "cand"):
            assert check[side] == dict(state="VERIFIED", reason=None)
    assert a["checks"]["model_input"]["contract"] == dict(ref=[], cand=["ABI"], pair=[])
    assert b["checks"]["letterbox"]["evidence"] == dict(ref=[], cand=["MISSING"], pair=[])
    assert brief["attachments"]["verified"] == 16
    assert brief["attachments"]["failed"] == brief["attachments"]["absent"] == 0


def test_recheck_distinguishes_two_histories_with_the_same_current_report(tmp_path):
    p = Pair(tmp_path)
    old = []
    for label, rc in (("diff", 1), ("pass", 0)):
        p.runs["c"]["run_id"] = "old-" + label
        p.put("c", "model_input", p.tensor(rc))
        p.check(rc)
        old.append(p.out / "report.json")
    p.runs["c"]["run_id"] = "fresh"
    briefs = []
    links = []
    for prev, change in zip(old, ("resolved", "unchanged"), strict=True):
        brief, _, _ = run(p, "PASS", label=change, prev=prev)
        assert brief["changes"][change] == 1
        path = tmp_path / change
        digest = [
            sha(file.read_bytes()) for file in (prev, path / "report.json", path / "changes.json")
        ]
        assert digest[1] == brief["report_sha256"]
        briefs.append(brief)
        links.append(digest)
    assert links[0][1] == links[1][1] and links[0][0] != links[1][0] and links[0][2] != links[1][2]
    for i, brief in enumerate(briefs):
        identity = [brief[k + "_sha256"] for k in ("previous", "current", "changes")]
        assert identity == links[i] and identity != links[1 - i]
        selected, _, _ = run(p, "PASS", label=f"history-{i}", sample=1, prev=old[i])
        assert selected["cases"][0]["change"] == ("resolved", "unchanged")[i]
        assert [selected[k + "_sha256"] for k in ("previous", "current", "changes")] == identity


@pytest.mark.parametrize("business", [False, True])
def test_exact_or_business_tolerance_on_a_five_millionths_residual(tmp_path, business):
    p = Pair(tmp_path)
    candidate = p.tensor()
    candidate[0, 1, 1, 2] = 0.000005
    left = p.put("r", "model_input", p.tensor())
    right = p.put("c", "model_input", candidate)
    args = [left, right, *(("--atol", "0.00001") if business else ())]
    expected = 0 if business else 1
    raw = parse(invoke(tmp_path, expected, "diff", *args, "--json").stdout)
    quick = agent(tmp_path, "diff", "PASS" if business else "DIFF", *args)
    assert quick["atol"] == raw["atol"] == (1e-5 if business else 0.0)
    assert quick["rtol"] == raw["rtol"] == 0
    assert quick["metrics"] == raw["result"]["metrics"]
    assert quick["metrics"]["different_elements"] == expected
    assert quick["metrics"]["max_abs"] == float(candidate[0, 1, 1, 2])
    assert quick["first_at_xyc"] == (None if business else [2, 1, 1])
    p.policy["atol"] = quick["atol"]
    formal, _, _ = run(p, quick["status"], sample=1)
    assert formal["cases"][0]["checks"]["model_input"]["numeric"] == (
        "WITHIN_TOLERANCE" if business else "DIFF"
    )


@pytest.mark.parametrize("ambiguous", [False, True])
def test_correctable_layout_diagnostics(tmp_path, ambiguous):
    path = tmp_path / f"{SECRET}.npy"
    np.save(path, np.zeros((1, 3, 4, 3 if ambiguous else 5), "<f4"), allow_pickle=False)
    brief = agent(
        tmp_path,
        "diff",
        "ERROR",
        path,
        path,
        *([] if ambiguous else ["--layout", "nhwc"]),
        error="INVALID_ARGUMENT",
    )
    assert brief["error"]["reason"] == ("LAYOUT_AMBIGUOUS" if ambiguous else "LAYOUT_CONFLICT")


def test_identical_run_ids_explain_the_rejection(tmp_path):
    p = Pair(tmp_path)
    p.runs["c"]["run_id"] = p.runs["r"]["run_id"] = SECRET
    p.prepare()
    out = tmp_path / "same"
    brief = agent(
        tmp_path, "compare", "ERROR", *batch_args(tmp_path), "-o", out, error="INPUT_READ"
    )
    assert not out.exists() and brief["error"]["reason"] == "SAME_RUN_ID"


@pytest.mark.parametrize("missing", [False, True])
def test_closed_diagnostic_pipe_does_not_break_json(tmp_path, missing):
    # EPIPE on all Unix targets, including hosts without /dev/full.
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    try:
        p = subprocess.run(
            [BIN, "diff", "--agent", *([SECRET, SECRET] if missing else [])],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=write_fd,
            timeout=5,
        )
    finally:
        os.close(write_fd)
    assert p.returncode == 2 and len(p.stdout.splitlines()) == 1
    payload = parse(p.stdout)
    clean(payload)
    assert payload["status"] == "ERROR" and payload["exit_code"] == 2
    assert payload["error"]["code"] == ("INPUT_READ" if missing else "INVALID_ARGUMENT")
