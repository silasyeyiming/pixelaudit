"""Offline export and reader. Generate all materials independently of the shipped examples."""

import json
import os
import shutil
from copy import deepcopy

import numpy as np
import pytest
from test_protocol import Pair, invoke, load, sha, validate, write
from test_v52_originals import fixture

from examples.verify_handoff import verify


def prepare(p):
    p.prepare()
    for src, dst in (("r", "reference"), ("c", "candidate")):
        (p.root / src).rename(p.root / dst)
    p.originals.rename(p.root / "originals")
    return p.root


def generate(tmp_path, *, html=False):
    p = fixture(tmp_path, tuple(f"secret-{i:02}" for i in range(1, 6)))
    # id order is deliberately different on the reference side.
    p.put("c", "model_input", p.tensor(1), index=1)
    del p.item("c", 2)["stages"]["decoded"]
    p.item("c", 2)["stages"]["model_input"]["channels"] = "BGR"
    p.item("c", 3)["source_sha256"] = sha(b"other origin")
    a = p.tensor()
    a[0, 2, 1, 3] = np.float32(0.5)
    p.put("c", "model_input", a, index=4)
    path = tmp_path / "结果 2026"
    args = [] if html else ["--no-html"]
    material = prepare(p)
    proc = invoke(2, "compare", "--batch", material, *args, "--agent", "-o", path)
    (tmp_path / "brief.json").write_bytes(proc.stdout)
    return path, material, json.loads(proc.stdout)


def read(root, code, *args, fail=None, env=None):
    proc = invoke(code, "inspect", root, "--agent", *args, env=env)
    d = json.loads(proc.stdout)
    assert d["format"] == "pixelaudit.inspect/1" and d["captures_rechecked"] is False
    if fail:
        assert code == 2 and d["read_status"] == "ERROR"
        assert d["status"] is d["source_exit_code"] is None
        assert d["error"]["code"] == fail and d["error"]["next_step"]
        assert not set(d) & {"summary", "cases", "ticket"}
    else:
        assert d["status"] == ["PASS", "DIFF", "INCOMPLETE"][code]
        assert (
            d["source_exit_code"] == code and d["read_status"] == "OK" and d["integrity"] == "MATCH"
        )
    return d


@pytest.mark.parametrize("html", [False, True])
def test_read_without_sources_select_outside_summary_and_keep_exit(tmp_path, html):
    root, source, brief = generate(tmp_path, html=html)
    assert [c["sample"] for c in brief["cases"]] == [2, 3, 4]
    assert brief["omitted_cases"] == 1
    validate("report-v2", load(root / "report.json"))
    verified = verify(tmp_path / "brief.json", root)
    assert verified["binding"] == "MATCH" and verified["source_status"] == "INCOMPLETE"
    assert verified["source_exit_code"] == 2 and not verified["captures_rechecked"]
    raw = (root / "review.json").read_bytes()
    review = json.loads(raw)
    assert review["format"] == "pixelaudit.review/1"
    assert review["action"]["sample"] == 4 and "候选端" in review["action"]["next_step"]
    assert review["ticket_omitted"] == 1 and "省略 1" in review["ticket"]
    assert review["ticket_samples"] == [4, 2, 3]
    for forbidden in (
        "secret-",
        "fill_bgr",
        "data/",
        "row_mae",
        "column_mae",
        "log.txt",
        str(tmp_path),
    ):
        assert forbidden not in raw.decode()
    shutil.rmtree(source)
    root = root.rename(tmp_path / "完全 离线")
    for file in root.iterdir():
        if file.name not in ("report.json", "attachments.json", "explain.json", "review.json"):
            file.unlink()
    inventory = {f.name: sha(f.read_bytes()) for f in root.iterdir()}
    summary = read(root, 2)
    assert summary["cases"] == [] and summary["expectation"] == "NOT_PROVIDED"
    assert summary["summary"] == dict(
        total=5, passed=1, incomplete=2, confirmed_diff=3, input_diff=3, incomplete_with_diff=1
    )
    assert summary["originals"] == dict(requested=True, verified=4, failed=1, extra=0)
    assert read(root, 2, "--sample", 1)["cases"][0]["status"] == "PASS"
    selected = read(root, 2, "--sample", 5, "--expect", sha(raw))
    assert selected["expectation"] == "MATCH" and selected["history"] == "NOT_APPLICABLE"
    (item,) = selected["cases"]
    assert item == review["cases"][4]
    fp = item["explain"]["fp16"]
    assert (
        fp["status"] == "RESIDUAL"
        and fp["different_elements"]
        == fp["unequal_elements"]
        == fp["original_different_elements"]
        == 1
    )
    assert fp["max_at_xyc"] == [3, 1, 2] and fp["max_abs"] == 0.5
    assert not fp["informative"]
    rows = read(root, 2, "--all")["cases"]
    assert rows == review["cases"]
    assert rows[2]["attachments"]["cand"]["gaps"]["decoded"] == dict(
        state="ABSENT", reason="NOT_DECLARED"
    )
    assert rows[2]["stages"]["model_input"]["numeric"] == "EQUAL"
    assert rows[2]["stages"]["model_input"]["codes"] == ["ABI"]
    assert rows[3]["original"]["cand_match"] == "MISMATCH"
    assert all("metrics" not in d for d in rows[3]["stages"].values())
    assert {f.name: sha(f.read_bytes()) for f in root.iterdir()} == inventory
    assert "#5" in invoke(2, "inspect", root, "--sample", 5).stdout.decode()


@pytest.mark.parametrize("index", [0, -1, 2, True, 1.0, "2", 6, None])
@pytest.mark.parametrize("doc", ["attachments", "review", "explain"])
def test_no_duplicate_or_bad_ordinals_even_if_digests_relinked(tmp_path, index, doc):
    root, _, _ = generate(tmp_path)
    path = root / (doc + ".json")
    data = load(path)
    data["cases"][0]["sample"] = index
    digest = write(path, data)
    if doc != "review":
        review = load(root / "review.json")
        review[doc + "_sha256"] = digest
        write(root / "review.json", review)
    read(root, 2, "--sample", 1, fail="DUPLICATE_OR_MISSING_SAMPLE")


def test_by_sample_not_table_position(tmp_path):
    root, _, _ = generate(tmp_path)
    record = load(root / "review.json")
    truth = deepcopy(record["cases"])
    record["cases"].reverse()
    for k in ("attachments", "explain"):
        path = root / (k + ".json")
        table = load(path)
        table["cases"] = table["cases"][2:] + table["cases"][:2]
        record[k + "_sha256"] = write(path, table)
    pin = write(root / "review.json", record)
    assert read(root, 2, "--all", "--expect", pin)["cases"] == truth
    assert read(root, 2, "--sample", 5)["cases"] == [truth[4]]
    record["cases"][0]["sample"], record["cases"][1]["sample"] = 4, 5
    write(root / "review.json", record)
    read(root, 2, fail="INDEX_MISMATCH")


@pytest.mark.parametrize("name", ["report", "attachments", "explain", "review"])
@pytest.mark.parametrize("method", ["symlink", "missing", "truncated", "changed", "over"])
def test_never_degrade_to_success(tmp_path, name, method):
    root, _, _ = generate(tmp_path)
    pin = sha((root / "review.json").read_bytes())
    path = root / f"{name}.json"
    other = path.rename(tmp_path / "备份")
    if method == "symlink":
        path.symlink_to(other)
    elif method == "truncated":
        path.write_bytes(other.read_bytes()[:-12])
    elif method == "changed":
        path.write_bytes(other.read_bytes() + b" ")
    elif method == "over":
        with path.open("wb") as f:
            f.truncate((8 << 20) + 1)
    if name != "review":
        expected = name.upper() + "_MISMATCH"
    elif method == "missing":
        expected = "MISSING_INDEX"
    elif method == "changed":
        expected = "EXPECT_MISMATCH"
    else:
        expected = "INVALID_INDEX"
    args = ["--expect", pin] if method == "changed" else []
    read(root, 2, *args, fail=expected)


@pytest.mark.parametrize(
    "target,code",
    [
        ("inject", "INDEX_MISMATCH"),
        ("duplicate", "INVALID_INDEX"),
        ("format", "UNSUPPORTED_VERSION"),
        ("status", "INDEX_MISMATCH"),
        ("metrics", "INDEX_MISMATCH"),
        ("action", "INDEX_MISMATCH"),
        ("underflow", "INVALID_INDEX"),
        ("boolean", "INDEX_MISMATCH"),
        ("counts", "INDEX_MISMATCH"),
        ("trial", "EXPLAIN_MISMATCH"),
        ("audit", "ATTACHMENTS_MISMATCH"),
        ("report", "REPORT_MISMATCH"),
    ],
)
def test_relinked_but_untrue(tmp_path, target, code):
    root, _, _ = generate(tmp_path)
    path = root / "review.json"
    review = load(path)
    first = review["cases"][0]
    if target == "inject":
        review["file"] = "../outside.json"
    elif target == "format":
        review["format"] = "pixelaudit.review/2"
    elif target == "status":
        review.update(exit_code=0, status="PASS")
    elif target == "metrics":
        first["stages"]["decoded"]["metrics"]["mean_abs"] = 1
    elif target == "action":
        review["action"]["next_step"] = "pass"
    elif target == "boolean":
        review["rtol"] = False
    elif target == "counts":
        review["summary"]["incomplete_with_diff"] = 0
    elif target == "trial":
        table = load(root / "explain.json")
        item = table["cases"][4]["fp16"]
        item["different_elements"] = 999
        review["cases"][4]["explain"]["fp16"] = item
        review["explain_sha256"] = write(root / "explain.json", table)
    elif target == "audit":
        table = load(root / "attachments.json")
        table["summary"]["verified"] = 999
        review["attachments"]["verified"] = 999
        review["attachments_sha256"] = write(root / "attachments.json", table)
    elif target == "report":
        report = load(root / "report.json")
        report.update(status="PASS", exit_code=0)
        review["report_sha256"] = write(root / "report.json", report)
    write(path, review)
    if target in ("duplicate", "underflow"):
        s = path.read_text()
        replacement = '"rtol": 0.0, "rtol": 0' if target == "duplicate" else '"rtol": 1e-400'
        assert '"rtol": 0.0' in s
        path.write_text(s.replace('"rtol": 0.0', replacement))
    read(root, 2, "--expect", sha(path.read_bytes()), fail=code)


def test_unmeasured_boundaries(tmp_path):
    p = Pair(tmp_path)
    p.check(0)
    root = p.out
    doc = load(root / "review.json")
    doc["rtol"] = 0
    pin = write(root / "review.json", doc)
    d = read(root, 0, "--all", "--expect", pin.upper())
    assert d["trials"] == "NOT_RUN" and "explain" not in d["cases"][0]
    assert d["originals"] == dict(requested=False, verified=0, failed=0, extra=0)
    assert d["cases"][0]["original"] is None and "未核原件" in d["ticket"]
    for args, code in [
        (["--expect", "f" * 64], "EXPECT_MISMATCH"),
        (["--expect", "not-a-pin"], "INVALID_ARGUMENT"),
        (["--sample", "0"], "SAMPLE_RANGE"),
        (["--sample", "2"], "SAMPLE_RANGE"),
        (["--sample", "1", "--all"], "INVALID_ARGUMENT"),
        (["--sample", 1, "--sample", 1], "INVALID_ARGUMENT"),
        (["--previous", "absent"], "UNEXPECTED_PREVIOUS"),
    ]:
        read(root, 2, *args, fail=code)
    read(root, 2, fail="BUILD_REQUIRED", env=dict(os.environ, PIXELAUDIT_REQUIRE_BUILD="1"))
    for k, reason in [
        ("build", "BUILD_BOUND"),
        ("changes", "CHANGES_MISMATCH"),
        ("explain", "EXPLAIN_MISMATCH"),
    ]:
        (root / f"{k}.json").write_bytes(b"{}")
        read(root, 2, fail=reason)
        (root / f"{k}.json").unlink()


def test_history_digest_and_missing_history(tmp_path):
    p = Pair(tmp_path, ("a", "b"))
    p.put("c", "model_input", p.tensor(1), index=0)
    p.check(1)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "repair"
    p.put("c", "model_input", p.tensor(), index=0)
    p.check(0, old=old)
    root = p.out
    unverified = read(root, 0, "--all")
    assert unverified["history"] == "UNVERIFIED" and "changes" not in unverified
    assert all("change" not in row for row in unverified["cases"])
    verified = read(root, 0, "--previous", old, "--all")
    assert verified["history"] == "VERIFIED" and verified["changes"]["resolved"] == 1
    assert [x["change"] for x in verified["cases"]] == ["resolved", "unchanged"]
    for bad in (root / "report.json", tmp_path / "missing.json"):
        read(root, 2, "--previous", bad, fail="PREVIOUS_MISMATCH")
    doc = load(root / "changes.json")
    doc["cases"][1]["change"] = "resolved"
    review = load(root / "review.json")
    review["changes"]["resolved"] += 1
    review["changes"]["unchanged"] -= 1
    review["cases"][1]["change"] = "resolved"
    review["changes_sha256"] = write(root / "changes.json", doc)
    write(root / "review.json", review)
    read(root, 2, "--previous", old, fail="CHANGES_MISMATCH")
    assert "changes" not in read(root, 0, "--all")
    (root / "changes.json").unlink()
    read(root, 2, fail="CHANGES_MISMATCH")


def test_batch_error_all_rows_pass(tmp_path):
    p = Pair(tmp_path)
    alien = deepcopy(p.item("r"))
    alien["id"] = "outside"
    alien["stages"]["decoded"]["sha256"] = "0" * 64
    p.runs["r"]["cases"].append(alien)
    p.check(2)
    d = read(p.out, 2, "--sample", 1)
    assert d["cases"][0]["status"] == "PASS" and d["errors"] == ["CASE_SET"]
    assert d["summary"]["passed"] == 1 and d["attachments"]["failed"] == 1
    assert d["attachments"]["by_side"]["ref"]["decoded"]["failed"] == 1


@pytest.mark.parametrize(
    "missing", ["suite.json", "policy.json", "originals", "reference", "candidate/run.json"]
)
def test_batch_no_fallback_or_combination(tmp_path, missing):
    root = prepare(fixture(tmp_path))
    out = tmp_path / "result"
    for key in ("--ref", "--cand", "--suite", "--policy", "--originals"):
        proc = invoke(2, "compare", "--batch", root, key, root, "--agent", "-o", out)
        assert json.loads(proc.stdout)["error"]["code"] == "INVALID_ARGUMENT"
    (root / missing).rename(tmp_path / "backup")
    assert missing in invoke(2, "compare", "--batch", root, "-o", out).stderr.decode()
    assert not out.exists()
