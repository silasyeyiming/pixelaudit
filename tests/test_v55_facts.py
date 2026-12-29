"""Report ordinals, historical provenance, and mixed-status contracts."""

from copy import deepcopy

import numpy as np
import pytest
from test_protocol import Pair, load, sha, write
from v55_contract import (
    FILES,
    FRESH,
    HISTORY,
    SAVED,
    SECRET,
    answer,
    sample,
    save_prior,
    unavailable,
)


def test_repaired_declaration_same_values(tmp_path):
    p = Pair(tmp_path, [SECRET + x for x in ("z", "a", "m")])
    p.item("c", 1)["stages"]["model_input"]["channels"] = "BGR"
    p.runs["r"]["cases"].reverse()
    p.check(1, out=tmp_path / "old")
    save_prior(p)
    p.item("c", 1)["stages"]["model_input"]["channels"] = "RGB"
    p.runs["c"]["cases"].insert(0, p.runs["c"]["cases"].pop(1))
    p.prepare()
    for cmd, mode, old, dest in [
        (FRESH, "RECOMPUTED", "BGR", "rebuilt"),
        (SAVED, "REPORT_ONLY", "UNKNOWN", "saved"),
    ]:
        doc = answer(tmp_path, 0, *cmd, output=dest)
        assert doc["checks"]["history"] == mode
        assert doc["focus"]["total"] == 1
        (row,) = doc["focus"]["items"]
        assert row["sample"] == 1 and row["change"] == "resolved"
        assert row["previous"]["status"] == "DIFF" and row["current"]["status"] == "PASS"
        expected = dict(
            stage="model_input",
            side="cand",
            field="channels",
            expected="RGB",
            previous=old,
            current="RGB",
        )
        assert any(expected.items() <= item.items() for item in row["contracts"])
        prev, now = (row[when]["model_input"] for when in ("previous", "current"))
        assert prev["max_abs"] == now["max_abs"] == 0
        assert now["nonzero_elements"] == 0
        if mode == "RECOMPUTED":
            assert prev["nonzero_elements"] == 0
        else:
            assert prev["nonzero_elements"] is None and prev["nonzero_reason"] == "NOT_RECORDED"
            assert all(x["previous"] == "UNKNOWN" for x in row["contracts"])
        lookup = load(tmp_path / dest / "evidence.json")["cases"][0]
        assert (lookup["sample"], lookup["suite"], lookup["ref"], lookup["cand"]) == (1, 1, 1, 0)
        assert lookup["previous"] == (1 if mode == "RECOMPUTED" else None)
        pin = doc["review_sha256"]
        assert (
            sample(
                tmp_path,
                0,
                1,
                "--expect",
                pin,
                "--previous",
                dest + "/previous.json",
                directory=dest,
            )
            == row
        )


def test_two_nonzero_one_excess(tmp_path):
    p = Pair(tmp_path, size=(9, 6))
    p.policy["atol"] = 2**-20
    save_prior(p)
    now = p.tensor()
    now[0, 2, 5, 7] = 0.25
    now[0, 0, 0, 1] = 2**-21
    p.put("c", "model_input", now)
    p.prepare()
    doc = answer(tmp_path, 1, *FRESH)
    (row,) = doc["focus"]["items"]
    assert row["change"] == "new" and row["current"]["first_diff"] == "model_input"
    assert row["previous"]["model_input"]["nonzero_elements"] == 0
    metrics = row["current"]["model_input"]
    assert metrics["nonzero_elements"] == 2 and metrics["over_tolerance_elements"] == 1
    assert metrics["max_abs"] == 0.25
    assert metrics["max_at_xyc"] == metrics["first_over_xyc"] == [7, 5, 2]
    assert sample(tmp_path, 1, 1, *HISTORY, "--expect", doc["review_sha256"]) == row


@pytest.mark.parametrize("sides", [("r",), ("c",), ("r", "c")])
@pytest.mark.parametrize(
    "field,bad,required",
    [
        ("channels", "BGR", "RGB"),
        ("layout", "NHWC", "NCHW"),
        ("dtype", "|u1", "<f4"),
        ("shape", [1, 3, 4, 6], [1, 3, 4, 5]),
    ],
)
def test_equal_values_do_not_erase_a_bad_contract(tmp_path, sides, field, bad, required):
    p = Pair(tmp_path)
    for side in sides:
        if field == "channels":
            p.item(side)["stages"]["model_input"]["channels"] = bad
        elif field == "layout":
            p.put(side, "model_input", np.zeros((1, p.h, p.w, 3), "<f4"), layout=bad)
        elif field == "dtype":
            p.put(side, "model_input", p.tensor().astype(bad))
        else:
            p.put(side, "model_input", np.zeros(bad, "<f4"))
    p.prepare()
    result = answer(tmp_path, 1, "compare", *FILES)
    (row,) = result["focus"]["items"]
    assert row["current"]["first_diff"] == "model_input"
    assert "previous" not in row and "change" not in row
    by_side = {"r": "ref", "c": "cand"}
    declarations = [d for d in row["contracts"] if d["field"] == field]
    assert sorted(d["side"] for d in declarations) == sorted(by_side[s] for s in sides)
    for d in declarations:
        assert d["stage"] == "model_input"
        assert d["expected"] == required and d["current"] == bad and "previous" not in d
        if field == "shape":
            assert d["measured_current"] == bad
    metrics = row["current"]["model_input"]
    if len(sides) == 2 or field == "channels":
        assert metrics["nonzero_elements"] == metrics["over_tolerance_elements"] == 0
    else:
        unavailable(metrics, "NOT_COMPARABLE")
    assert sample(tmp_path, 1) == row


def test_union_of_observed_declarations_when_the_fault_moves(tmp_path):
    p = Pair(tmp_path)
    p.item("r")["stages"]["model_input"]["channels"] = "BGR"
    p.item("c")["stages"]["model_input"]["channels"] = "BGR"
    save_prior(p)
    p.put("c", "model_input", p.tensor().astype("|u1"))
    p.prepare()
    (row,) = answer(tmp_path, 1, *FRESH)["focus"]["items"]
    assert row["change"] == "persistent"
    fields = {(d["side"], d["field"]): [d["previous"], d["current"]] for d in row["contracts"]}
    assert fields == {
        ("ref", "channels"): ["BGR", "BGR"],
        ("cand", "channels"): ["BGR", "RGB"],
        ("cand", "dtype"): ["<f4", "|u1"],
    }
    assert row["previous"]["model_input"]["nonzero_elements"] == 0
    unavailable(row["current"]["model_input"], "NOT_COMPARABLE")
    assert sample(tmp_path, 1, 1, *HISTORY) == row


def test_missing_current_declaration_cannot_be_inferred_from_the_prior(tmp_path):
    p = Pair(tmp_path)
    p.item()["stages"]["model_input"]["channels"] = "BGR"
    save_prior(p)
    del p.item()["stages"]["model_input"]
    p.prepare()
    row = answer(tmp_path, 2, *FRESH)["focus"]["items"][0]
    assert row["change"] == "unverified"
    assert row["current"]["final_input"] == "INCOMPLETE"
    unavailable(row["current"]["model_input"], "NOT_COMPARABLE")
    assert any(x["side"] == "cand" and x["reason"] == "NOT_DECLARED" for x in row["gaps"])
    assert any(
        x["field"] == "channels" and x["previous"] == "BGR" and x["current"] == "NOT_DECLARED"
        for x in row["contracts"]
    )
    assert sample(tmp_path, 2, 1, *HISTORY) == row


def test_invalid_declared_shape_does_not_prove_header_or_numeric_equality(tmp_path):
    p = Pair(tmp_path)
    p.item()["stages"]["model_input"]["shape"] = [1, 3, 4, 6]  # header is [1,3,4,5]
    p.prepare()
    row = answer(tmp_path, 2, "compare", *FILES)["focus"]["items"][0]
    assert row["current"]["first_diff"] is None
    assert any(x["side"] == "cand" and x["reason"] == "SCHEMA" for x in row["gaps"])
    for contract in row["contracts"]:
        assert contract["measured_current"] is None
    unavailable(row["current"]["model_input"], "NOT_COMPARABLE")
    assert sample(tmp_path, 2) == row


def test_overlap_uses_inclusion_exclusion_and_geometry_does_not_decide_input(tmp_path):
    p = Pair(tmp_path, ["a", "b", "c", "d"])
    del p.item("c", 0)["stages"]["decoded"]
    p.put("c", "model_input", p.tensor(0.5), index=0)
    del p.item("r", 1)["stages"]["decoded"]
    p.item("c", 2)["geometry"].update(resized_wh=[5, 3], pad_ltrb=[0, 0, 0, 1])
    del p.item("c", 2)["stages"]["resized"]
    p.prepare()
    result = answer(tmp_path, 2, "compare", *FILES)
    assert result["summary"] == {
        "total": 4,
        "passed": 1,
        "incomplete": 2,
        "confirmed_diff": 2,
        "incomplete_with_diff": 1,
        "input_diff": 1,
    }
    assert result["comparable"] == {"decoded": 2, "resized": 3, "letterbox": 4, "model_input": 4}
    assert result["skipped"] == {"decoded": 0, "resized": 1, "letterbox": 0, "model_input": 0}
    mixed, missing, geometry = result["focus"]["items"]
    assert mixed["current"]["first_diff"] == "model_input"
    assert mixed["current"]["status"] == "INCOMPLETE" and mixed["current"]["final_input"] == "DIFF"
    assert missing["current"]["first_diff"] is None
    assert (
        missing["current"]["status"] == "INCOMPLETE" and missing["current"]["final_input"] == "PASS"
    )
    assert geometry["current"]["first_diff"] == "letterbox"
    assert geometry["current"]["status"] == "DIFF" and geometry["current"]["final_input"] == "PASS"
    for row, side in [(mixed, "cand"), (missing, "ref")]:
        assert any(
            x["stage"] == "decoded" and x["side"] == side and x["reason"] == "NOT_DECLARED"
            for x in row["gaps"]
        )
    assert sample(tmp_path, 2, 4)["current"]["status"] == "PASS"


@pytest.mark.parametrize(
    "kind,decision", [("synthetic", "SYNTHETIC_ONLY"), ("captured", "PASS_IN_SCOPE")]
)
def test_uncollected_optional_stage_is_skipped_and_pass_scope_is_explicit(tmp_path, kind, decision):
    p = Pair(tmp_path)
    p.suite["kind"] = kind
    for side in ("r", "c"):
        p.runs[side]["producer"]["kind"] = kind
        del p.item(side)["stages"]["resized"]
    p.prepare()
    result = answer(tmp_path, 0, "compare", *FILES)
    assert result["scope"] == kind and result["decision"] == decision
    assert result["checks"]["history"] == "NONE"
    assert result["skipped"]["resized"] == 1 and result["comparable"]["resized"] == 0
    assert result["focus"]["total"] == result["focus"]["remaining"] == 0
    row = sample(tmp_path, 0)
    assert row["current"]["status"] == "PASS" and row["gaps"] == []


def test_all_stages_quarantined_by_wrong_source(tmp_path):
    p = Pair(tmp_path)
    p.item()["source_sha256"] = sha(b"wrong")
    p.item()["stages"]["model_input"]["channels"] = "BGR"
    p.prepare()
    result = answer(tmp_path, 2, "compare", *FILES)
    assert not any(result["comparable"].values())
    assert result["summary"]["confirmed_diff"] == 0
    (row,) = result["focus"]["items"]
    assert row["current"]["first_diff"] is None and row["current"]["final_input"] == "INCOMPLETE"
    assert any(x["reason"] == "SOURCE_MISMATCH" and x["side"] == "cand" for x in row["gaps"])
    unavailable(row["current"]["model_input"], "NOT_COMPARABLE")
    assert sample(tmp_path, 2) == row


@pytest.mark.parametrize("problem", ["duplicate", "extra", "missing"])
def test_case_set_mismatch_never_releases(tmp_path, problem):
    p = Pair(tmp_path, ["z", "a"])
    rows = p.runs["c"]["cases"]
    if problem == "missing":
        rows.pop(1)
    else:
        rows.append(deepcopy(rows[0]))
        if problem == "extra":
            rows[-1]["id"] = "other"
    p.prepare()
    result = answer(tmp_path, 2, "compare", *FILES, error=problem == "duplicate")
    if problem == "duplicate":
        assert not (tmp_path / "audit").exists()
    else:
        assert "CASE_SET" in result["errors"]
        assert [row["sample"] for row in result["focus"]["items"]] == (
            [1] if problem == "missing" else []
        )
        assert answer(tmp_path, 2, "inspect", "audit")["summary"] == result["summary"]


@pytest.mark.parametrize("wrong", ["policy", "reference", "producer", "version", "same-run"])
def test_saved_report_must_match_the_comparison_scope(tmp_path, wrong):
    p = Pair(tmp_path)
    p.check(0, out=tmp_path / "old")
    p.runs["c"]["run_id"] = "new"
    if wrong == "policy":
        p.policy["rtol"] = 0.2
    elif wrong == "reference":
        p.runs["r"]["run_id"] = "other-reference"
    elif wrong == "producer":
        p.runs["c"]["producer"]["entry"] = "unrelated"
    elif wrong == "version":
        # Copy the report alone so that version validation, not a stale index, rejects it.
        report = load(tmp_path / "old/report.json")
        report["engine_version"] = "0.1.0-alpha.5.4"
        write(tmp_path / "untrusted.json", report)
    else:
        p.runs["c"]["run_id"] = "c"
    p.prepare()
    cmd = ("recheck", "--previous", "untrusted.json", *FILES) if wrong == "version" else SAVED
    err = answer(tmp_path, 2, *cmd, error=True)
    assert err["error"]["reason"] == "BASELINE_CHANGED"
    assert not (tmp_path / "audit").exists()


def test_old_report_does_not_distinguish_a_bad_dtype_from_bad_channels(tmp_path):
    p = Pair(tmp_path)
    # The old channels were RGB, so guessing BGR from ABI is demonstrably wrong.
    p.put("c", "model_input", p.tensor().astype("|u1"))
    p.check(1, out=tmp_path / "old")
    save_prior(p)
    p.put("c", "model_input", p.tensor())
    p.prepare()
    computed = answer(tmp_path, 0, *FRESH)
    reported = answer(tmp_path, 0, *SAVED, output="snapshot")
    (live,) = computed["focus"]["items"]
    (old,) = reported["focus"]["items"]
    assert live["change"] == old["change"] == "resolved"
    assert {(d["field"], d["previous"], d["current"]) for d in live["contracts"]} == {
        ("dtype", "|u1", "<f4")
    }
    assert {d["field"] for d in old["contracts"]} == {"channels", "layout", "dtype"}
    assert all(d["previous"] == "UNKNOWN" for d in old["contracts"])
    assert not any(d["current"] == "BGR" for d in old["contracts"])
    assert (
        sample(tmp_path, 0, 1, "--previous", "snapshot/previous.json", directory="snapshot") == old
    )


def test_unpaired_optional_nhwc_and_inactive_stage_do_not_grow_violations(tmp_path):
    p = Pair(tmp_path)
    p.put("r", "resized", np.zeros((1, p.h, p.w, 3), "|u1"), layout="NHWC")
    del p.item("c")["stages"]["resized"]
    save_prior(p)
    p.prepare()
    fresh = answer(tmp_path, 0, *FRESH)
    assert fresh["skipped"]["resized"] == fresh["baseline"]["skipped"]["resized"] == 1
    row = sample(tmp_path, 0, 1, *HISTORY)
    assert row["change"] == "unchanged" and not row["contracts"] and not row["gaps"]
    p.policy["mode"] = "input"
    p.item("c")["stages"]["decoded"]["channels"] = "RGB"
    p.prepare()
    current = answer(tmp_path, 0, "compare", *FILES, output="only-input")
    assert current["skipped"] == dict(decoded=1, resized=1, letterbox=1, model_input=0)
    row = sample(tmp_path, 0, directory="only-input")
    assert not row["contracts"] and not row["gaps"]


@pytest.mark.parametrize("problem", ["missing", "geometry", "hash", "source"])
def test_action_does_not_label_a_different_gap(tmp_path, problem):
    p = Pair(tmp_path)
    del p.item("r")["stages"]["decoded"]
    case = p.item("c")
    if problem == "missing":
        del case["stages"]["model_input"]
    if problem == "geometry":
        case["geometry"]["pad_ltrb"] = [1, 0, 0, 0]
    if problem == "hash":
        case["stages"]["letterbox"]["sha256"] = "1" * 64
    if problem == "source":
        case["source_sha256"] = "1" * 64
    p.prepare()
    direct = answer(tmp_path, 2, "compare", *FILES)
    checked = answer(tmp_path, 2, "inspect", "audit", "--expect", direct["review_sha256"])
    for view in [direct, checked]:
        gaps = view["focus"]["items"][0]["gaps"]
        assert len(gaps) > 1 and any(g["side"] == "ref" and g["stage"] == "decoded" for g in gaps)
        assert view["next_step"].startswith("#1 ")
        assert "ref decoded" not in view["next_step"]
        if problem == "missing":
            assert "送模" in view["next_step"]
