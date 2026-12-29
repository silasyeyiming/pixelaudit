"""Exercise the short answer and its direct references without any private archives."""

import json
import os
import shlex
import shutil
from copy import deepcopy

import jsonschema
import numpy as np
import pytest
from test_live import LOCAL, prepare, producer
from test_protocol import ROOT, Pair, invoke, load, sha, validate, write
from test_v52_originals import png

FILES = ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]


def answer(root, code, *args, target="answer", error=None, byte_limit=None):
    out = root / target
    proc = invoke(code, *args, "--answer", "-o", out, cwd=root, env=LOCAL)
    assert proc.stdout.endswith(b"\n") and proc.stdout.count(b"\n") == 1
    if byte_limit is not None:
        assert len(proc.stdout) <= byte_limit
    for secret in (str(root), "private-", "data/", ".npy", "ignored child stdout"):
        assert secret.encode() not in proc.stdout + proc.stderr
    doc = json.loads(proc.stdout)
    validate("answer", doc)
    assert doc["exit_code"] == code and doc["command"] == args[0]
    if error:
        assert doc["status"] == "ERROR" and doc["error"]["reason"] == error
        assert not {"decision", "summary", "changes", "exceptions", "inspect"} & doc.keys()
        return doc
    assert doc["status"] == ["PASS", "DIFF", "INCOMPLETE"][code]
    base = out / doc["directory"]
    for name in (
        "report",
        "review",
        "evidence",
        *(("changes", "previous") if "changes" in doc else ()),
    ):
        assert doc[name + "_sha256"] == sha((base / (name + ".json")).read_bytes())
    assert not {"index.html", "PixelAudit.md", "handoff.json"} & {p.name for p in base.iterdir()}
    review = load(base / "review.json")
    for key in ("summary", "errors", "originals", "status", "exit_code"):
        assert doc[key] == review[key]
    return doc


def archive(root, doc):
    # This command is relative to the output root, including in pair mode.
    args = shlex.split(doc["inspect"])
    assert args[:6] == ["pixelaudit", "inspect", doc["directory"], "--all", "--agent", "--expect"]
    assert args[6] == doc["review_sha256"]
    assert args[7:] == (["--previous", "previous.json"] if "changes" in doc else [])
    read = json.loads(invoke(doc["exit_code"], *args[1:], cwd=root, env=LOCAL).stdout)
    assert read["read_status"] == "OK" and read["expectation"] == "MATCH"
    assert read["captures_rechecked"] is False and read["status"] == doc["status"]
    assert read["history"] == ("VERIFIED" if "changes" in doc else "NOT_APPLICABLE")
    assert len(read["cases"]) == doc["summary"]["total"]
    return read["cases"]


def golden_batch(root, project):
    # Reproduce the public illustrations with unrelated pixels, names and order.
    count = 9 if project == "P1" else 10
    p = Pair(root, [f"private-{n:02d}" for n in range(1, count + 1)], size=(120, 120))
    originals = root / "originals"
    originals.mkdir()
    raw = png((120, 120))
    for i, row in enumerate(p.suite["cases"]):
        (originals / (row["id"] + ".png")).write_bytes(raw)
        for item in (row, p.item("c", i), p.item("r", i)):
            item["source_sha256"] = sha(raw)
    trial_inputs = {}
    if project == "P2":
        for n, changed in [(3, 43153), (5, 40598), (7, 43150)]:
            ref = p.tensor()
            ref.ravel()[:changed] = 0.3
            p.put("r", "model_input", ref, index=n - 1)
            p.put("c", "model_input", ref, index=n - 1)
            trial_inputs[n] = ref.astype("<f2").astype("<f4")
        trial_inputs[5].flat[0] = 0.5
        trial_inputs[7].flat[0] = np.nextafter(trial_inputs[7].flat[0], np.float32(0))
    for n in (2, 5, 7, 9):
        p.put("c", "model_input", p.tensor(0.75), index=n - 1)
    p.runs["r"]["cases"].reverse()
    p.prepare()
    shutil.copytree(root / "c", root / "previous")
    p.runs["c"]["run_id"] = "private-after"
    for n in (2, 5, 7, 9):
        p.put("c", "model_input", p.tensor(), index=n - 1)
    for n, tensor in trial_inputs.items():
        p.put("c", "model_input", tensor, index=n - 1)
    if project == "P2":
        del p.item("c", 5)["stages"]["decoded"]
        p.item("c", 7)["stages"]["model_input"]["channels"] = "BGR"
    rows = p.runs["c"]["cases"]
    p.runs["c"]["cases"] = rows[1:] + rows[:1]
    p.prepare()
    (root / "r").rename(root / "reference")
    (root / "c").rename(root / "candidate")


@pytest.mark.parametrize("project,code,pairs", [("P1", 0, 72), ("P2", 2, 79)])
def test_two_public_projections_and_direct_local_references(tmp_path, project, code, pairs):
    expected = load(ROOT / "tests/projection.json")[project]["illustration"]
    batch = tmp_path / "private-材料 目录"
    golden_batch(batch, project)
    doc = answer(
        tmp_path,
        code,
        "recheck",
        "--previous-run",
        batch / "previous",
        "--batch",
        batch,
        byte_limit=4096,
    )
    assert doc["status"] == expected["status"]
    assert doc["checks"]["history"] == "RECOMPUTED"
    assert doc["checks"]["current"] == "RECORDS_READ"
    assert doc["checks"]["build"] == "NOT_VERIFIED"
    assert doc["checks"]["archive"] == "NOT_RUN"
    assert doc["checks"]["trials"] == "EXECUTED"
    assert doc["decision"] == ("HOLD" if code else "PASS_IN_SCOPE")
    assert {k: v["samples"] for k, v in doc["changes"].items()} == expected["change_samples"]
    assert all(
        v["total"] == v["returned"] == len(v["samples"]) and v["remaining"] == 0
        for v in doc["changes"].values()
    )
    assert sum(v["total"] for v in doc["changes"].values()) == doc["summary"]["total"]
    out = tmp_path / "answer"
    cases = archive(out, doc)
    rows = doc["exceptions"]["items"]
    assert len(rows) == doc["exceptions"]["total"] == len(expected["current_exceptions"])
    assert not doc["exceptions"]["remaining"]
    for item, sample in zip(rows, expected["current_exceptions"], strict=True):
        assert item["sample"] == sample["sample"] and item["status"] == sample["status"]
        assert item["first_diff"] == sample["first_diff"] and item["final_input"] == sample["final"]
        assert item.get("fp16_trial") == sample.get("fp16_trial")
        assert item["issues"].keys() == sample["issues"].keys()
        for stage, issue in item["issues"].items():
            full = cases[item["sample"] - 1]["stages"][stage]
            for attr in ("ref_codes", "cand_codes", "codes"):
                assert full[attr] == sample["issues"][stage][attr]
            if stage == "model_input":
                assert issue["different_elements"] == sample["model_input_different_elements"]
                for key in ("different_pixels", "different_elements", "max_abs", "max_at_xyc"):
                    assert issue[key] == full["metrics"][key]
    if project == "P2":
        missing, conflict = rows[2], rows[4]
        assert missing["issues"]["decoded"] == {
            "numeric": "UNAVAILABLE",
            "evidence": {"cand": ["MISSING"]},
        }
        issue = conflict["issues"]["model_input"]
        assert issue["numeric"] == "EQUAL" and issue["max_abs"] == 0 and issue["max_at_xyc"] is None
        assert issue["violations"] == {"cand": ["ABI"]} and issue["required"] == "<f4 NCHW RGB"
        assert issue["declared"]["cand"]["channels"] == "BGR"
    reports = [load(out / name) for name in ("previous.json", "report.json")]
    assert (
        sum(
            stage["metrics"] is not None
            for report in reports
            for case in report["cases"]
            for stage in case["stages"].values()
        )
        == pairs
    )
    assert sum(doc["comparable"].values()) == pairs - 4 * len(cases)
    evidence = load(out / "evidence.json")
    assert len(evidence["cases"]) == len(cases)
    for role, name in [("ref", "reference"), ("cand", "candidate"), ("previous", "previous")]:
        manifest = batch / name / "run.json"
        source = evidence["history"] if role == "previous" else evidence["current"]["sources"][role]
        assert source["run_sha256"] == sha(manifest.read_bytes())
        records = load(manifest)["cases"]
        for i, item in enumerate(evidence["cases"]):
            assert item["sample"] == i + 1
            assert (
                records[item[role]]["id"]
                == reports[0]["cases"][i]["id"]
                == reports[1]["cases"][i]["id"]
            )
    for prefix, report in zip(["previous-", ""], reports, strict=True):
        source = evidence["history" if prefix else "current"]
        for name in ["attachments", "explain"]:
            path = out / f"{prefix}{name}.json"
            assert sha(path.read_bytes()) == source[name + "_sha256"]
            table = load(path)
            assert [c["sample"] for c in table["cases"]] == list(range(1, 1 + len(cases)))
            assert table["report_sha256"] == doc["previous_sha256" if prefix else "report_sha256"]
        assert report["status"] == ("DIFF" if prefix else doc["status"])


def test_overlap_and_independent_evidence(tmp_path):
    p = Pair(tmp_path, ("private-1", "private-2", "private-3"))
    del p.item("c", 0)["stages"]["decoded"]
    p.item("c", 0)["stages"]["model_input"]["channels"] = "BGR"
    p.item("r", 1)["source_sha256"] = sha(b"another source")
    p.item("r", 1)["stages"]["decoded"]["sha256"] = "a" * 64
    # A missing geometry need not erase valid numerical evidence from this stage.
    del p.item("c", 2)["geometry"]
    p.put("c", "letterbox", p.image(1), index=2)
    p.prepare()
    d = answer(tmp_path, 2, "compare", *FILES)
    assert d["summary"] == dict(
        total=3, passed=0, confirmed_diff=2, incomplete=3, incomplete_with_diff=2, input_diff=1
    )
    assert d["errors"] == []
    assert d["error_counts"] == {
        "ABI": 1,
        "HASH": 1,
        "MISSING": 2,
        "SOURCE_MISMATCH": 1,
        "VALUE": 1,
    }
    first, second, third = d["exceptions"]["items"]
    assert first["first_diff"] == "model_input"
    assert first["issues"]["decoded"]["evidence"] == {"cand": ["MISSING"]}
    assert first["issues"]["model_input"]["violations"] == {"cand": ["ABI"]}
    assert second["first_diff"] is None
    assert set(second["issues"]["decoded"]["evidence"]["ref"]) == {"HASH", "SOURCE_MISMATCH"}
    assert all("different_elements" not in item for item in second["issues"].values())
    assert third["final_input"] == "PASS" and third["first_diff"] == "letterbox"
    measured = third["issues"]["letterbox"]
    assert measured["different_elements"] == 60 and measured["numeric"] == "DIFF"
    assert measured["evidence"] == {"cand": ["MISSING"]} and measured["violations"] == {
        "pair": ["VALUE"]
    }
    assert len(archive(tmp_path / "answer", d)) == 3


def test_all_pass_with_extra_record_still_blocks_batch(tmp_path):
    p = Pair(tmp_path)
    extra = deepcopy(p.item("c"))
    extra["id"] = "private-outside"
    extra["stages"]["model_input"]["sha256"] = "0" * 64
    p.runs["c"]["cases"].append(extra)
    p.prepare()
    d = answer(tmp_path, 2, "compare", *FILES)
    assert d["status"] == "INCOMPLETE" and d["decision"] == "HOLD"
    assert d["errors"] == ["CASE_SET"] and d["summary"]["passed"] == 1
    assert d["attachments"]["failed"] == 1 and d["attachments"]["reasons"] == {"HASH": 1}
    assert d["exceptions"] == dict(items=[], total=0, returned=0, remaining=0)


def relink_and_read(output, evidence, *args):
    # Supply the newly linked pin. A checksum mismatch alone must not be the
    # reason these internally inconsistent archives are rejected.
    review = load(output / "review.json")
    review["evidence_sha256"] = write(output / "evidence.json", evidence)
    pin = write(output / "review.json", review)
    p = invoke(2, "inspect", output, "--agent", "--sample", 1, "--expect", pin, *args)
    result = json.loads(p.stdout)
    assert result["read_status"] == "ERROR" and result["status"] is None
    return result["error"]["code"]


@pytest.mark.parametrize("side", ["ref", "cand"])
@pytest.mark.parametrize("mismatch", ["extra", "missing"])
def test_batch_error_cannot_hide_a_false_missing_record(tmp_path, side, mismatch):
    p = Pair(tmp_path, ("private-a", "private-b"))
    records = p.runs[side[0]]["cases"]
    if mismatch == "extra":
        records.append(dict(records[0], id="private-outside"))
    else:
        records.pop()
    p.prepare()
    doc = answer(tmp_path, 2, "compare", *FILES)
    output = tmp_path / "answer"
    assert doc["errors"] == ["CASE_SET"]
    full = archive(output, doc)
    assert full[1]["status"] == ("PASS" if mismatch == "extra" else "INCOMPLETE")
    evidence = load(output / "evidence.json")
    location = evidence["cases"][1]
    assert location[side] == (1 if mismatch == "extra" else None)
    location[side] = None if mismatch == "extra" else 1
    assert relink_and_read(output, evidence) == "EVIDENCE_MISMATCH"


@pytest.mark.parametrize("table", ["attachments", "explain"])
def test_history_tables_checked_even_when_reading_another_sample(tmp_path, table):
    p = Pair(tmp_path, ("private-a", "private-b"))
    p.prepare()
    shutil.copytree(tmp_path / "c", tmp_path / "previous")
    p.runs["c"]["run_id"] = "private-new"
    p.prepare()
    doc = answer(tmp_path, 0, "recheck", "--previous-run", "previous", *FILES)
    output = tmp_path / "answer"
    assert archive(output, doc)[0]["change"] == "unchanged"
    evidence = load(output / "evidence.json")
    path = output / f"previous-{table}.json"
    data = load(path)
    case = data["cases"][1]
    if table == "attachments":
        case["stages"]["decoded"]["cand"] = {"state": "ABSENT", "reason": "NOT_DECLARED"}
    else:
        case["fp16"]["different_elements"] = 99999
    evidence["history"][table + "_sha256"] = write(path, data)
    code = relink_and_read(output, evidence, "--previous", output / "previous.json")
    assert code == "PREVIOUS_MISMATCH"


def test_zero_violations_under_tolerance_does_not_claim_exact_equality(tmp_path):
    p = Pair(tmp_path)
    p.policy["atol"] = 0.25
    p.put("c", "model_input", p.tensor(0.125), channels="BGR")
    p.prepare()
    doc = answer(tmp_path, 1, "compare", *FILES)
    issue = doc["exceptions"]["items"][0]["issues"]["model_input"]
    assert issue["numeric"] == "WITHIN_TOLERANCE"
    assert issue["different_elements"] == 0 and issue["max_abs"] == 0.125
    assert issue["max_at_xyc"] == [0, 0, 0] and issue["violations"] == {"cand": ["ABI"]}
    issue["numeric"] = "EQUAL"
    with pytest.raises(jsonschema.ValidationError):
        validate("answer", doc)


def test_cross_stage_common_shift_is_out_of_scope(tmp_path):
    p = Pair(tmp_path)
    shared = p.image()
    shared[0, 1, 2] = 1
    for side in ("r", "c"):
        p.put(side, "resized", shared)
        assert np.count_nonzero(shared != np.load(tmp_path / side / "data/letterbox-None.npy")) == 1
    p.prepare()
    d = answer(tmp_path, 0, "compare", *FILES)
    assert (
        d["decision"] == "PASS_IN_SCOPE" and d["checks"]["within_side_continuity"] == "NOT_CHECKED"
    )
    assert d["originals"] == {"requested": False, "verified": 0, "failed": 0, "extra": 0}
    assert d["comparable"] == dict(decoded=1, resized=1, letterbox=1, model_input=1)
    assert "同端" in d["scope_note"]


def test_one_row_geometry_and_final_input_are_independent(tmp_path):
    p = Pair(tmp_path)
    p.put("c", "resized", p.image()[:-1])
    p.item()["geometry"].update(resized_wh=[5, 3], pad_ltrb=[0, 0, 0, 1])
    p.prepare()
    d = answer(tmp_path, 1, "compare", *FILES)
    (item,) = d["exceptions"]["items"]
    assert item["first_diff"] == "resized" and item["final_input"] == "PASS"
    assert item["issues"]["resized"]["violations"] == {"pair": ["SHAPE"]}
    assert item["issues"]["resized"]["numeric"] == "UNAVAILABLE"
    assert item["issues"]["letterbox"]["violations"] == {"pair": ["GEOMETRY"]}
    assert item["issues"]["letterbox"]["numeric"] == "EQUAL"
    assert item["padding_trial"] == "UNAVAILABLE"
    (case,) = archive(tmp_path / "answer", d)
    assert case["geometry"]["cand"]["pad_ltrb"] == [0, 0, 0, 1]
    assert case["explain"]["padding"]["reason"] == "GEOMETRY_MISMATCH"


def test_half_midpoints_and_subnormals_do_not_change_the_verdict(tmp_path):
    p = Pair(tmp_path)
    p.policy.update(atol=0, rtol=0, mode="input")
    a, b = p.tensor(), p.tensor()
    a[0, 0, 0, :4] = [0.5 + 2**-12, 0.5 + 3 * 2**-12, 2**-25, 3 * 2**-25]
    b[0, 0, 0, :4] = [0.5, 0.5 + 2**-10, 0, 2**-23]
    p.put("r", "model_input", a)
    p.put("c", "model_input", b)
    p.prepare()
    d = answer(tmp_path, 1, "compare", *FILES)
    assert d["skipped"] == dict(decoded=1, resized=1, letterbox=1, model_input=0)
    (item,) = d["exceptions"]["items"]
    assert item["fp16_trial"] == "EXACT" and item["final_input"] == "DIFF"
    issue = item["issues"]["model_input"]
    assert issue["different_elements"] == issue["different_pixels"] == 4
    assert issue["max_at_xyc"] == [0, 0, 0] and issue["max_abs"] == 2**-12
    trial = archive(tmp_path / "answer", d)[0]["explain"]["fp16"]
    assert trial["converted_elements"] == 4 and trial["different_elements"] == 0


def test_archive_does_not_claim_a_fresh_read(tmp_path):
    p = Pair(tmp_path)
    p.put("c", "model_input", p.tensor(0.75))
    p.prepare()
    answer(tmp_path, 1, "compare", *FILES, target="old")
    file = p.put("c", "model_input", p.tensor())
    p.runs["c"]["run_id"] = "private-fixed"
    p.prepare()
    args = ["recheck", "--previous", "old/report.json", *FILES]
    saved = answer(tmp_path, 0, *args)
    assert saved["checks"]["history"] == "REPORT_ONLY"
    assert saved["changes"]["resolved"]["samples"] == [1]
    assert not (tmp_path / "answer/previous-attachments.json").exists()
    file.unlink()
    assert archive(tmp_path / "answer", saved)[0]["change"] == "resolved"
    live = answer(tmp_path, 2, *args, target="live")
    assert live["changes"]["resolved"]["total"] == 0
    assert live["changes"]["unverified"]["samples"] == [1]
    assert live["attachments"]["failed"] == 1
    assert live["exceptions"]["items"][0]["issues"]["model_input"]["evidence"] == {
        "cand": ["MISSING"]
    }


def test_each_page_has_accurate_totals_and_checked_continuation(tmp_path):
    p = Pair(tmp_path, [f"private-{n:03d}" for n in range(1, 97)])
    for i in range(40):
        p.put("c", "model_input", p.tensor(1), index=i)
    p.prepare()
    shutil.copytree(tmp_path / "c", tmp_path / "old")
    for i in range(40):
        p.put("c", "model_input", p.tensor(), index=i)
        p.put("c", "model_input", p.tensor(1), index=40 + i)
    del p.item("c", 95)["stages"]["decoded"]
    p.item("c", 95)["stages"]["model_input"]["channels"] = "BGR"
    p.runs["c"]["run_id"] = "private-new"
    p.prepare()
    d = answer(tmp_path, 2, "recheck", "--previous-run", "old", *FILES)
    assert d["summary"]["incomplete_with_diff"] == 1 and d["error_counts"]["ABI"] == 1
    out = tmp_path / "answer"
    full = archive(out, d)
    assert len(full) == 96 and full[-1]["change"] == "unverified"
    for key, page in d["changes"].items():
        samples = [row["sample"] for row in full if row["change"] == key]
        assert page["samples"] == samples[: d["limits"]["per_change"]]
        assert page["returned"] == len(page["samples"])
        assert page["total"] == len(samples) == page["remaining"] + page["returned"]
    assert d["changes"]["new"]["remaining"] == d["changes"]["resolved"]["remaining"] == 8
    page = d["exceptions"]
    assert page["total"] == 41 and page["remaining"] + page["returned"] == 41
    assert page["returned"] == len(page["items"]) == d["limits"]["exceptions"]
    assert [row["sample"] for row in page["items"]] == list(range(41, 41 + page["returned"]))
    # Choosing a passing case cannot hide corruption in a different case.
    report = out / "report.json"
    report.write_bytes(report.read_bytes() + b" ")
    check = invoke(2, "inspect", out, "--agent", "--sample", 1, "--previous", out / "previous.json")
    assert json.loads(check.stdout)["read_status"] == "ERROR"


def test_live_answer_uses_output_root_for_read_only_followup(tmp_path):
    prepare(tmp_path)
    trusted = producer(tmp_path, "private-pipeline")
    doc = answer(
        tmp_path,
        0,
        "pair",
        "--images",
        "pictures",
        "--ref-program",
        trusted,
        "--cand-program",
        trusted,
        "--width",
        5,
        "--height",
        4,
        "--full",
    )
    assert doc["directory"] == "report"
    assert doc["checks"]["current"] == "LIVE_PAIR" and doc["checks"]["build"] == "NOT_VERIFIED"
    assert doc["checks"]["live_sources"] == "PNG_BY_CONTENT"
    assert doc["originals"]["requested"] is False and doc["originals"]["verified"] == 0
    assert "--originals" not in doc["next_step"]
    assert archive(tmp_path / "answer", doc)[0]["status"] == "PASS"


@pytest.mark.parametrize("option", ["--agent", "--json", "--handoff"])
def test_failure_has_no_business_verdict_or_sensitive_text(tmp_path, option):
    p = Pair(tmp_path)
    p.prepare()
    err = answer(tmp_path, 2, "compare", *FILES, option, error="INVALID_ARGUMENT")
    assert not (tmp_path / "answer").exists()
    schema = load(ROOT / "contracts/answer.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    assert not validator.is_valid(err | {"decision": "PASS_IN_SCOPE"})
    assert not validator.is_valid(err | {"exit_code": 0})
    assert not validator.is_valid(err | {"summary": {}})
    valid = answer(tmp_path, 0, "compare", *FILES)
    assert not validator.is_valid(valid | {"exit_code": 2})
    assert not validator.is_valid(valid | {"status": "ERROR"})
    assert not validator.is_valid(valid | {"errors": ["CASE_SET"]})
    assert not validator.is_valid(valid | {"previous_sha256": "a" * 64})
    assert not validator.is_valid(valid | {"directory": "../private-path"})


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write in a read-only directory")
def test_read_only_destination_has_no_business_verdict(tmp_path):
    p = Pair(tmp_path)
    p.prepare()
    dest = tmp_path / "private-readonly"
    dest.mkdir()
    dest.chmod(0o555)
    try:
        answer(tmp_path, 2, "compare", *FILES, target=dest / "out", error="OUTPUT_WRITE")
        assert not list(dest.iterdir())
    finally:
        dest.chmod(0o755)
