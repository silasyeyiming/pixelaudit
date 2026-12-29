"""Q5: an archive must be checked as a whole, before filtering or pagination."""

import json
from io import BytesIO

import jsonschema
import numpy as np
import pytest
from PIL import Image
from test_live import LOCAL
from test_protocol import ROOT, Pair, invoke, load, sha, write
from v55_contract import FILES, FRESH, HISTORY, SAVED, answer, sample, save_prior


def export(root):
    p = Pair(root, ["a", "b"])
    p.item("c", 0)["stages"]["model_input"]["channels"] = "BGR"
    save_prior(p)
    p.item("c", 0)["stages"]["model_input"]["channels"] = "RGB"
    now = p.tensor()
    now[0, 2, 1, 3] = 0.5
    now[0, 0, 0, 0] = 2**-22
    p.put("c", "model_input", now, index=1)
    p.prepare()
    return answer(root, 1, *FRESH)


def refresh(folder, evidence):
    review = load(folder / "review.json")
    review["evidence_sha256"] = write(folder / "evidence.json", evidence)
    return write(folder / "review.json", review)


def reject(root, *opts):
    # Ask for only #1. Corruption in #2 or the old round must also be detected.
    err = answer(root, 2, "inspect", "audit", "--sample", 1, *opts, error=True)
    assert err["error"] and err["read_status"] == "ERROR"
    return err


def test_history_not_requested_cannot_influence_focus_or_leak_old_values(tmp_path):
    original = export(tmp_path)
    pin = ("--expect", original["review_sha256"])
    validated = answer(tmp_path, 1, "inspect", "audit", *HISTORY, *pin)
    assert validated["focus"]["items"] == original["focus"]["items"]
    assert validated["checks"]["history"] == "RECOMPUTED"
    current = answer(tmp_path, 1, "inspect", "audit", *pin)
    assert current["checks"]["history"] == "UNVERIFIED"
    assert "changes" not in current and "environment_change_count" not in current
    assert [x["sample"] for x in current["focus"]["items"]] == [2]
    assert current["focus"]["total"] == 1 and current["focus"]["remaining"] == 0
    for i in (1, 2):
        row = sample(tmp_path, 1, i, *pin)
        assert "previous" not in row and "change" not in row and row["contracts"] == []
        assert "BGR" not in json.dumps(row)
        assert row["current"] == original["focus"]["items"][i - 1]["current"]


@pytest.mark.parametrize(
    "member",
    [
        "report",
        "review",
        "evidence",
        "changes",
        "previous",
        "attachments",
        "explain",
        "previous-attachments",
        "previous-explain",
    ],
)
def test_independently_pinned_package_rejects_one_modified_member(tmp_path, member):
    original = export(tmp_path)
    path = tmp_path / "audit" / f"{member}.json"
    path.write_bytes(path.read_bytes() + b" ")
    reject(tmp_path, *HISTORY, "--expect", original["review_sha256"])


def test_missing_bound_history_is_different_from_not_supplying_the_option(tmp_path):
    export(tmp_path)
    (tmp_path / "audit/previous.json").unlink()
    reject(tmp_path, *HISTORY)
    reject(tmp_path)


@pytest.mark.parametrize(
    "pin", ["report_sha256", "evidence_sha256", "changes_sha256", "previous_sha256"]
)
def test_independent_expectation_is_the_review_digest_only(tmp_path, pin):
    original = export(tmp_path)
    assert original[pin] != original["review_sha256"]
    err = reject(tmp_path, *HISTORY, "--expect", original[pin])
    assert "EXPECT_MISMATCH" in err["error"].values()


@pytest.mark.parametrize(
    "path,value",
    [
        (("current", "model_input", "nonzero_elements"), 0),
        (("current", "model_input", "nonzero_elements"), 61),  # only 60 elements
        (("current", "model_input", "nonzero_elements"), 3),  # 0 rounded changes, 2 unequal
        (("current", "model_input", "first_over_xyc"), None),
        (("current", "model_input", "first_over_xyc"), [5, 0, 0]),
        (("current", "model_input", "first_over_xyc"), [1, 1, 1]),  # sole excess is peak, rtol=0
        (("current", "model_input", "cand", "channels"), "BGR"),  # no ABI violation
        (("current", "model_input", "ref"), None),  # verified reference
        (("current", "decoded", "nonzero_elements"), 1),  # bitwise equal uint8
        (("prior", "model_input", "nonzero_elements"), 1),
        (("prior", "decoded", "ref", "layout"), "NCHW"),
        (("source_wh",), [9, 8]),
        (("sample",), 1),
        (("suite",), 0),
        (("previous",), 0),
        (("prior", "model_input", "ref", "unknown"), "new"),
    ],
)
def test_semantic_contradiction_survives_rebinding_of_local_digests(tmp_path, path, value):
    export(tmp_path)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    node = evidence["cases"][1]
    for key in path[:-1]:
        node = node[key]
    assert node.get(path[-1]) != value
    node[path[-1]] = value
    refresh(folder, evidence)
    # No independent digest here. The archive contradicts its own verified facts.
    reject(tmp_path, *HISTORY)


def test_recomputed_history_cannot_hide_an_abi_violation_after_local_rebinding(tmp_path):
    export(tmp_path)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    declared = evidence["cases"][0]["prior"]["model_input"]["cand"]
    assert declared["channels"] == "BGR"
    declared["channels"] = "RGB"
    refresh(folder, evidence)
    reject(tmp_path, *HISTORY)
    reject(tmp_path)


def test_report_only_cannot_acquire_declarations_by_copying_from_another_archive(tmp_path):
    export(tmp_path)
    invoke(1, "compare", *FILES[:-1], "prior", "--answer", "-o", "old", cwd=tmp_path, env=LOCAL)
    answer(tmp_path, 1, *SAVED, output="saved")
    fresh = load(tmp_path / "audit/evidence.json")
    folder = tmp_path / "saved"
    saved = load(folder / "evidence.json")
    assert saved["history"]["mode"] == "REPORT_ONLY"
    saved["cases"][0]["prior"] = fresh["cases"][0]["prior"]
    refresh(folder, saved)
    answer(tmp_path, 2, "inspect", "saved", "--previous", "saved/previous.json", error=True)


@pytest.mark.parametrize("before", [False, True])
def test_rebinding_impossible_half_trial_cannot_rewrite_a_sample(tmp_path, before):
    export(tmp_path)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    name = "previous-explain.json" if before else "explain.json"
    trial = load(folder / name)
    trial["cases"][1]["fp16"]["original_different_elements"] = 99999
    digest = write(folder / name, trial)
    evidence["history" if before else "current"]["explain_sha256"] = digest
    if not before:
        review = load(folder / "review.json")
        review["explain_sha256"] = digest
        review["cases"][1]["explain"]["fp16"] = trial["cases"][1]["fp16"]
        write(folder / "review.json", review)
    refresh(folder, evidence)
    reject(tmp_path, *HISTORY)


def test_archive_lives_without_originals_but_new_comparison_must_check_them(tmp_path):
    p = Pair(tmp_path)
    originals = tmp_path / "originals"
    originals.mkdir()
    png = BytesIO()
    Image.new("RGB", (p.w, p.h), 0).save(png, format="PNG")
    data = png.getvalue()
    source = originals / (p.ids[0] + ".png")
    source.write_bytes(data)
    for item in (p.suite["cases"][0], p.item("r"), p.item("c")):
        item["source_sha256"] = sha(data)
    p.prepare()
    args = ("compare", *FILES, "--originals", "originals")
    fresh = answer(tmp_path, 0, *args)
    pin = ("--expect", fresh["review_sha256"])
    checked = answer(tmp_path, 0, "inspect", "audit", *pin)
    source.unlink()
    assert answer(tmp_path, 0, "inspect", "audit", *pin) == checked
    missing = answer(tmp_path, 2, *args, output="missing")
    assert missing["originals"]["failed"] == 1
    assert missing["summary"]["confirmed_diff"] == 0
    Image.new("RGB", (p.w, p.h), 1).save(source)
    wrong = answer(tmp_path, 2, *args, output="wrong")
    assert wrong["originals"]["failed"] == 1
    assert wrong["summary"]["confirmed_diff"] == 0
    for f in (
        tmp_path / "c/run.json",
        tmp_path / "r/run.json",
        tmp_path / "suite.json",
        tmp_path / "policy.json",
    ):
        f.unlink()
    assert answer(tmp_path, 0, "inspect", "audit", *pin) == checked


def test_closed_schemas_reject_injected_fields_and_impossible_states(tmp_path):
    fresh = export(tmp_path)
    evidence = load(tmp_path / "audit/evidence.json")
    for name, doc in (("answer-v2", fresh), ("evidence-v2", evidence)):
        schema = load(ROOT / f"contracts/{name}.schema.json")
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        assert not validator.is_valid({**doc, "raw_manifest": "unapproved"})
        assert not validator.is_valid({**doc, "format": "pixelaudit.answer/1"})
        if name == "answer-v2":
            assert not validator.is_valid({**doc, "status": "PASS", "exit_code": 1})
            assert not validator.is_valid({**doc, "decision": "PASS_IN_SCOPE"})
            row = doc["focus"]["items"][1]
            row["current"]["model_input"]["nonzero_elements"] = -1
            assert not validator.is_valid(doc)
        else:
            doc["cases"][1]["current"]["model_input"]["cand"]["extra"] = "unexpected"
            assert not validator.is_valid(doc)


def test_unmeasured_pair_cannot_be_relabelled_as_compatible(tmp_path):
    p = Pair(tmp_path)
    p.put("c", "model_input", p.tensor().astype("|u1"))
    p.prepare()
    answer(tmp_path, 1, "compare", *FILES)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    stage = evidence["cases"][0]["current"]["model_input"]
    assert stage["nonzero_elements"] is None and stage["cand"]["dtype"] == "|u1"
    # Same shape, same layout, same dtype now. The cand ABI violation remains true,
    # but there is no measurement even though neither input is quarantined.
    stage["cand"].update(dtype="<f4", channels="BGR")
    refresh(folder, evidence)
    reject(tmp_path)


def test_snapshot_cannot_be_relabelled_as_a_live_capture(tmp_path):
    p = Pair(tmp_path)
    p.prepare()
    answer(tmp_path, 0, "compare", *FILES)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    current = evidence["current"]
    current["mode"] = "LIVE_PAIR"
    for side in ("ref", "cand"):
        current["sources"][side].update(capture_sha256="b" * 64, program_sha256="c" * 64)
    refresh(folder, evidence)
    reject(tmp_path)


def test_evidence_rows_join_by_sample_even_when_storage_order_changes(tmp_path):
    expected = export(tmp_path)
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    evidence["cases"].reverse()
    pin = refresh(folder, evidence)
    for n in (1, 2):
        assert (
            sample(tmp_path, 1, n, *HISTORY, "--expect", pin) == expected["focus"]["items"][n - 1]
        )
    rows = evidence["cases"]
    rows[0]["sample"], rows[1]["sample"] = 1, 2
    refresh(folder, evidence)
    reject(tmp_path, *HISTORY)


def test_first_excess_channel_must_leave_space_for_the_claimed_count(tmp_path):
    p = Pair(tmp_path)
    image = p.image()
    image[1, 2, :] = [2, 3, 9]
    p.put("c", "decoded", image)
    p.prepare()
    result = answer(tmp_path, 1, "compare", *FILES)
    first = result["focus"]["items"][0]["current"]["stages"]["decoded"]
    assert first["over_tolerance_elements"] == 3 and first["over_tolerance_pixels"] == 1
    assert first["max_at_xyc"] == [2, 1, 2] and first["first_over_xyc"] == [2, 1, 0]
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    # Once channel 0 is excluded only two elements of the one pixel remain.
    evidence["cases"][0]["current"]["decoded"]["first_over_xyc"] = [2, 1, 1]
    refresh(folder, evidence)
    reject(tmp_path)


def test_nonzero_count_must_support_the_sum_even_under_rounding(tmp_path):
    p = Pair(tmp_path)
    p.policy.update(atol=0.01, rtol=0.0)
    a = p.tensor(0.3)  # every element changes under the independent FP16 trial
    b = a.copy()
    b[0, 0, 0, 0] = 0.8
    b[0, 0, 0, 1:] = 0.309
    p.put("r", "model_input", a)
    p.put("c", "model_input", b)
    p.prepare()
    result = answer(tmp_path, 1, "compare", *FILES)
    actual = result["focus"]["items"][0]["current"]["model_input"]
    assert actual["nonzero_elements"] == 5 and actual["over_tolerance_elements"] == 1
    folder = tmp_path / "audit"
    evidence = load(folder / "evidence.json")
    # A peak of 0.5 and only one other change within tolerance bound the sum by 0.51.
    # The report's mean implies a sum above 0.535.
    metrics = load(folder / "report.json")["cases"][0]["stages"]["model_input"]["metrics"]
    assert metrics["mean_abs"] * a.size > metrics["max_abs"] + p.policy["atol"]
    evidence["cases"][0]["current"]["model_input"]["nonzero_elements"] = 2
    refresh(folder, evidence)
    reject(tmp_path)


@pytest.mark.parametrize("contradiction", ["u8_peak", "u8_total", "fp_range", "layout"])
def test_rebound_declarations_must_be_compatible_with_observations(tmp_path, contradiction):
    # The common ABI code and shapes alone are insufficient to reject these edits.
    p = Pair(tmp_path, size=(3, 7))
    for s in ("c", "r"):
        if contradiction == "layout":
            # Both interpretations of [1,3,7,3] are legal arrays. Only one
            # agrees with the separately observed width and height.
            p.put(s, "resized", np.zeros((1, 3, 7, 3), dtype="uint8"), layout="NCHW")
        else:
            a = p.tensor()
            if s == "c":
                a[0, 0, 0, 0] = dict(u8_peak=0.5, u8_total=1, fp_range=255)[contradiction]
                if contradiction == "u8_total":
                    a[0, 1, 0, 0] = 0.5
            if contradiction == "fp_range":
                a = a.astype("uint8")
            p.put(s, "model_input", a, channels="BGR")
    p.prepare()
    good = answer(tmp_path, 1, "compare", *FILES)
    answer(tmp_path, 1, "inspect", "audit", "--expect", good["review_sha256"])
    directory = tmp_path / "audit"
    evidence = load(directory / "evidence.json")
    current = evidence["cases"][0]["current"]
    for side in ("ref", "cand"):
        if contradiction == "layout":
            current["resized"][side]["layout"] = "NHWC"
        else:
            current["model_input"][side]["dtype"] = "<f4" if contradiction == "fp_range" else "|u1"
    refresh(directory, evidence)
    reject(tmp_path)


def test_uint8_equal_peaks_share_the_first_coordinate(tmp_path):
    p = Pair(tmp_path)
    image = p.image()
    image[0, 1, :] = [0, 2, 2]
    p.put("c", "decoded", image)
    p.prepare()
    good = answer(tmp_path, 1, "compare", *FILES)
    answer(tmp_path, 1, "inspect", "audit", "--expect", good["review_sha256"])
    directory = tmp_path / "audit"
    evidence = load(directory / "evidence.json")
    stage = evidence["cases"][0]["current"]["decoded"]
    assert stage["first_over_xyc"] == [1, 0, 1]
    # Two byte differences sum to 4 at maximum 2. The first one must be a peak.
    stage["first_over_xyc"] = [1, 0, 0]
    refresh(directory, evidence)
    reject(tmp_path)


@pytest.mark.parametrize("wrong", ["impossible_peak", "last_channel", "same_pixel", "last_pixel"])
def test_report_only_recheck_rejects_impossible_old_byte_statistics(tmp_path, wrong):
    p = Pair(tmp_path)
    stage = "model_input" if wrong == "impossible_peak" else "decoded"
    if stage == "model_input":
        for side in "rc":
            x = p.tensor().astype("uint8")
            if side == "c":
                x[0, 0, 0, 0] = 255
            p.put(side, stage, x, channels="BGR")
    else:
        image = p.image()
        image[0, 1, :] = [2, 2, 0]
        if wrong == "last_pixel":
            image[0, 1, 1] = 0
            image[0, 2, 0] = 2
        p.put("c", stage, image)
    p.prepare()
    answer(tmp_path, 1, "compare", *FILES, output="old")
    report = load(tmp_path / "old/report.json")
    metrics = report["cases"][0]["stages"][stage]["metrics"]
    p.runs["c"]["run_id"] = "other"
    p.put("c", stage, p.tensor() if stage == "model_input" else p.image())
    p.prepare()
    good = answer(tmp_path, 1 if stage == "model_input" else 0, *SAVED, output="valid")
    assert good["checks"]["history"] == "REPORT_ONLY"
    if wrong == "impossible_peak":
        metrics["max_abs"] = 255.5
        metrics["mean_abs"] = 255.5 / (p.w * p.h * 3)
    elif wrong == "last_pixel":
        assert metrics["different_pixels"] == 2
        metrics["max_at_xyc"] = [p.w - 1, p.h - 1, 0]
    else:
        metrics["max_at_xyc"] = [p.w - 1, p.h - 1, 2] if wrong == "last_channel" else [1, 0, 2]
    write(tmp_path / "altered.json", report)
    bad = answer(tmp_path, 2, "recheck", "--previous", "altered.json", *FILES, error=True)
    assert "BASELINE_CHANGED" in bad["error"].values()
    assert not (tmp_path / "audit").exists()
