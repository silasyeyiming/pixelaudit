"""Black-box summary contract. Synthetic answers are independent of the group builder."""

import json
from copy import deepcopy

import pytest
from test_protocol import invoke, load, sha, validate, write
from v6_boundaries import FILES, HISTORY, INPUT, INPUT_DELTA, KNOWN, fixture

FORMAT = "pixelaudit.summary/1"


def call(root, code, *args, error=False):
    p = invoke(code, *args, "--summary", cwd=root)
    assert p.stdout.endswith(b"\n") and len(p.stdout.splitlines()) == 1
    assert not p.stderr
    assert all(word.encode() not in p.stdout for word in (str(root), "item-", "data/", "PRIVATE"))
    d = json.loads(p.stdout)
    assert d["format"] == FORMAT and d["redacted"] is True
    assert d["exit_code"] == code
    validate("summary", d)
    if error:
        assert code == 2 and d["status"] == d["operation_status"] == "ERROR"
        assert d["decision"] == "HOLD" and d["next_step"]
        assert d["error"]["can_continue"] is False
        assert not d.keys() & {"groups", "detail", "review_sha256", "summary"}
        return d
    assert d["operation_status"] == "OK" and d["status"] != "ERROR"
    limit = 262144 if "--cursor" in args else 8192
    if "--sample" in args and d["summary"]["total"] != 96:
        limit = 49152
    assert len(p.stdout) <= limit
    if args[0] == "inspect":
        assert d["read_status"] == "OK" and d["checks"]["archive"] == "VERIFIED"
    else:
        assert d["checks"]["archive"] == "NOT_RUN"
    n = d["summary"]
    assert (
        n["passed"] + n["incomplete"] + n["confirmed_diff"] - n["incomplete_with_diff"]
        == n["total"]
    )
    return d


def direct(root, code, history=False, out="audit", extras=()):
    cmd = ("recheck", "--previous-run", "prior") if history else ("compare",)
    d = call(root, code, *cmd, *FILES, "-o", out, *extras)
    assert d["review_sha256"] == sha((root / out / "review.json").read_bytes())
    assert d["checks"]["history"] == ("RECOMPUTED" if history else "NONE")
    return d


def inspect(root, first, *options, history=False, out="audit", error=False):
    old = ("--previous", out + "/previous.json") if history else ()
    return call(
        root,
        2 if error else first["exit_code"],
        "inspect",
        out,
        "--expect",
        first["review_sha256"],
        *old,
        *options,
        error=error,
    )


def expand(group):
    ns = [n for start, end in group["members"] for n in range(start, end + 1)]
    assert len(ns) == group["count"] and ns[0] == group["representative"]
    assert ns == sorted(set(ns))
    return ns


def pages(root, first, history=False):
    d = first
    groups = []
    while True:
        page = d["page"]
        assert page["before"] == len(groups)
        assert page["returned"] == len(d["groups"])
        groups.extend(d["groups"])
        assert page["remaining"] == d["group_count"] - len(groups)
        if not page["remaining"]:
            assert page["next_cursor"] is None
            break
        assert page["next_cursor"]
        d = inspect(root, first, "--cursor", page["next_cursor"], history=history)
        assert d["groups"] and d["review_sha256"] == first["review_sha256"]
    ns = [n for g in groups for n in expand(g)]
    assert sorted(ns) == list(range(1, first["summary"]["total"] + 1))
    return groups


@pytest.mark.parametrize("history", [False, True])
@pytest.mark.parametrize("position", [1, 48, 96])
@pytest.mark.parametrize("exception", ["pixel", "gap"])
def test_identical_peak_is_not_the_group_key(tmp_path, history, position, exception):
    names = ["R5"] * 96
    gap = exception == "gap"
    if gap:
        names[position - 1] = "N2_overlap"
    p = fixture(tmp_path, names)
    if not gap:
        a = p.tensor(16 / 255)
        a.flat[94], a.flat[-1] = 0.625, 0.25
        p.put("c", INPUT, a, index=position - 1)
        p.prepare()
    first = direct(tmp_path, 2 if gap else 1, history)
    assert first["decision"] == "HOLD"
    assert first["next_step"].startswith(f"#{position} ")
    assert first["group_count"] == 2 and first["page"]["remaining"] == 0
    assert first["summary"]["confirmed_diff"] == 96
    assert first["summary"]["incomplete_with_diff"] == int(gap)
    rare, main = pages(tmp_path, first, history)
    assert expand(rare) == [position] and main["count"] == 95
    for g, pixels in [(main, 1), (rare, 1 if gap else 2)]:
        m = g["stages"][INPUT]
        assert m["over_tolerance_pixels"] == m["over_tolerance_elements"] == pixels
        assert m["max_at_xyc"] == m["first_over_xyc"] == [10, 0, 1]
        assert m["max_abs"]["min"] == m["max_abs"]["max"] == INPUT_DELTA["max_abs"]
    if gap:
        assert rare["gaps"] == [{"stage": "decoded", "side": "cand", "reason": "NOT_DECLARED"}]
    detail = inspect(tmp_path, first, "--sample", position, history=history)
    assert detail["detail"]["sample"] == position
    assert detail["detail"]["current"]["stages"][INPUT]["over_tolerance_pixels"] == (
        1 if gap else 2
    )


@pytest.mark.parametrize("history", [False, True])
def test_failures_precede_smaller_passing_groups(tmp_path, history):
    fixture(tmp_path, ["N1_pass", "H3_coordinates", "R5", "R5", "H3_coordinates"])
    first = direct(tmp_path, 1, history)
    groups = pages(tmp_path, first, history)
    assert [g["representative"] for g in groups] == ([3, 2, 1] if history else [2, 3, 1])
    assert first["sample_argv"][5] == str(groups[0]["representative"])
    assert groups[0]["status"] == groups[1]["status"] == "DIFF"
    assert groups[-1]["status"] == "PASS"


def test_case_set_blocks_even_when_no_in_scope_sample_failed(tmp_path):
    p = fixture(tmp_path, ["N1_pass"] * 3)
    extra = deepcopy(p.item("c"))
    extra["id"] = "PRIVATE-extra"
    extra["stages"][INPUT]["sha256"] = "0" * 64
    p.runs["c"]["cases"].append(extra)
    p.prepare()
    decision = direct(tmp_path, 2)
    assert decision["errors"] == ["CASE_SET"]
    assert decision["status"] == "INCOMPLETE" and decision["decision"] == "HOLD"
    assert decision["summary"]["passed"] == 3 and decision["summary"]["incomplete"] == 0
    assert "CASE_SET" in decision["handoff"]
    (group,) = pages(tmp_path, decision)
    assert group["status"] == "PASS"
    detail = inspect(tmp_path, decision, "--sample", 2)
    assert detail["decision"] == "HOLD" and detail["detail"]["current"]["status"] == "PASS"


def test_unknowns_and_count_axes_do_not_collapse(tmp_path):
    # Each adjacent mutation varies the peak amplitude, scalar count, nonzero count,
    # first over-tolerance position or pixel count. Earlier facts stay fixed.
    p = fixture(tmp_path, ["N1_pass"] * 9)
    for i, maximum in enumerate((0.625, 0.25, 0.625, 0.875, 0.625, 0.625, 0.625, 0.625, 0.875)):
        a = p.tensor(16 / 255)
        a[0, 1, 0, 10] = maximum
        if i == 2:
            a[0, 2, 0, 10] = 0.2
        if i in (4, 5, 6):
            a[0, 1, 3, 10] = 0.2
        if i == 5:
            a[0, 1, 3, 11] = KNOWN + 2**-21
        if i == 6:
            a[0, 1, 3, 10] = 16 / 255
            a[0, 1, 0, 1] = 0.2
        if i == 7:
            a[0, 1, 0, 10] = 16 / 255
            a[0, 1, 0, 1] = 0.2
            a[0, 1, 3, 10] = maximum
        p.put("c", INPUT, a, index=i)
    p.prepare()
    first = direct(tmp_path, 1)
    groups = pages(tmp_path, first)
    assert [expand(g) for g in groups] == [[3], [5], [6], [7], [8], [1, 2, 4, 9]]
    assert groups[0]["stages"][INPUT]["over_tolerance_pixels"] == 1
    assert groups[0]["stages"][INPUT]["over_tolerance_elements"] == 2
    assert groups[1]["stages"][INPUT]["nonzero_elements"] == 2
    assert groups[2]["stages"][INPUT]["nonzero_elements"] == 3
    assert groups[3]["stages"][INPUT]["first_over_xyc"] == [1, 0, 1]
    assert groups[4]["stages"][INPUT]["max_at_xyc"] == [10, 3, 1]
    assert groups[-1]["stages"][INPUT]["max_abs"] == {
        "min": 0.25 - KNOWN,
        "max": 0.875 - KNOWN,
        "min_sample": 2,
        "max_sample": 4,
    }


def test_distinct_physical_extents_and_gap_sides_stay_separate(tmp_path):
    p = fixture(tmp_path, ["N5_shape", "N5_shape", "N4_nonfinite", "R3_required", "N1_pass"])
    p.put("c", INPUT, p.tensor(16 / 255)[:, :, :-2, :].copy(), index=1)
    p.item("c", 4)["stages"].pop("decoded")
    p.prepare()
    first = direct(tmp_path, 2)
    groups = pages(tmp_path, first)
    assert [expand(g) for g in groups] == [[4], [5], [1], [2], [3]]
    assert [g["gaps"][0]["side"] for g in groups[:2]] == ["ref", "cand"]
    for g in groups[2:]:
        assert g["stages"][INPUT]["max_abs"] is None
        assert g["stages"][INPUT]["relation"] == "UNAVAILABLE"
    shapes = [
        inspect(tmp_path, first, "--sample", n)["detail"]["current"]["stages"][INPUT]["cand_shape"]
        for n in (1, 2)
    ]
    assert shapes == [[1, 3, 6, 12], [1, 3, 5, 12]]
    assert [g["stages"][INPUT]["cand_shape"] for g in groups[2:4]] == shapes
    assert all(g["stages"][INPUT]["ref_shape"] == [1, 3, 7, 12] for g in groups[2:4])
    assert "cand_shape" not in groups[-1]["stages"][INPUT]


@pytest.mark.parametrize("name", list(HISTORY))
def test_changes_are_issue_keys_not_peak_motion(tmp_path, name):
    fixture(tmp_path, [name])
    if name == "H4_report":
        call(tmp_path, 1, "compare", *FILES[:-1], "prior", "-o", "old")
        first = call(tmp_path, 1, "recheck", *FILES, "--previous", "old/report.json", "-o", "audit")
    else:
        first = direct(tmp_path, 1, history=True)
    (group,) = pages(tmp_path, first, history=True)
    d = inspect(tmp_path, first, "--sample", 1, history=True)
    row = d["detail"]
    assert row["change"] == group["change"] == "persistent"
    assert row["issues"] == group["issues"]
    assert sorted((k["side"], k["code"], k["change"]) for k in row["issues"]) == sorted(
        HISTORY[name]
    )
    if name == "H3_coordinates":
        assert row["previous"]["stages"][INPUT]["max_at_xyc"] == [8, 4, 2]
        assert row["current"]["stages"][INPUT]["max_at_xyc"] == [10, 0, 1]
    refs = d["references"]
    assert refs["changes.json"]["selector"] == "REPORT_ID"
    assert refs["previous.json"]["sha256"] == sha((tmp_path / "audit/previous.json").read_bytes())
    if name == "R6":
        assert "ABI.channels 未再观察到" in d["handoff"]
        assert "VALUE 新增" in d["handoff"]
        for file in ("report.json", "previous.json"):
            assert "/cases/0/stages/model_input/cand_codes" in refs[file]["fields"]
            assert "/cases/0/stages/model_input/codes" in refs[file]["fields"]
        assert "/prior/model_input/cand/channels" in refs["evidence.json"]["fields"]
        assert "/current/model_input/cand/channels" in refs["evidence.json"]["fields"]
    if name == "H4_report":
        assert d["checks"]["history"] == "REPORT_ONLY"
        assert all(x["field"] is None for x in row["issues"])
        assert not any(p.startswith("/prior") for p in refs["evidence.json"]["fields"])
        old = row["previous"]["stages"][INPUT]
        assert old["declared"] == {"ref": None, "cand": None} and old["nonzero_elements"] is None


def test_no_resolution_if_missing_evidence_and_unverified_view_has_no_changes(tmp_path):
    p = fixture(tmp_path, ["R6"])
    p.item("c")["stages"].pop(INPUT)
    p.prepare()
    first = direct(tmp_path, 2, history=True)
    now = inspect(tmp_path, first)
    assert now["checks"]["history"] == "UNVERIFIED"
    assert "changes" not in now and now["sample_argv"] is None
    assert not {"changes.json", "previous.json"} & now["references"].keys()
    assert all(g["change"] is None for g in now["groups"])
    assert (
        inspect(tmp_path, first, "--sample", 1, error=True)["error"]["reason"] == "HISTORY_REQUIRED"
    )
    d = inspect(tmp_path, first, "--sample", 1, history=True)["detail"]
    assert d["change"] == "unverified"
    assert d["current"]["stages"][INPUT]["max_abs"] is None
    assert all(k["change"] == "UNVERIFIED" for k in d["issues"])


def test_cursor_binds_view_and_location_and_cannot_move_across_reviews(tmp_path):
    p = fixture(
        tmp_path, ["R6", "R1", "R5", "R3", "H3_coordinates", "H2_codes", "N2_overlap", "N7_tie"]
    )
    first = direct(tmp_path, 2, history=True)
    cursor = first["page"]["next_cursor"]
    assert cursor and first["page"]["remaining"]
    full = pages(tmp_path, first, history=True)
    assert full[0]["representative"] == 7
    for token in [
        cursor + "PRIVATE",
        cursor[0] + "0" + cursor[1:],
        cursor.replace("." + str(first["page"]["returned"]) + ".", ".0."),
        "1.999.000",
        "2" + cursor[1:],
    ]:
        if token != cursor:
            bad = inspect(tmp_path, first, "--cursor", token, history=True, error=True)
            assert bad["error"]["reason"] == "CURSOR_MISMATCH"
    assert (
        inspect(tmp_path, first, "--cursor", cursor, error=True)["error"]["reason"]
        == "CURSOR_MISMATCH"
    )
    unverified = inspect(tmp_path, first)
    assert unverified["checks"]["history"] == "UNVERIFIED"
    assert unverified["page"]["next_cursor"] and unverified["page"]["next_cursor"] != cursor
    pages(tmp_path, unverified)
    bad = inspect(
        tmp_path, first, "--cursor", unverified["page"]["next_cursor"], history=True, error=True
    )
    assert bad["error"]["reason"] == "CURSOR_MISMATCH"
    p.runs["c"]["run_id"] = "PRIVATE-run"
    p.prepare()
    other = direct(tmp_path, 2, history=True, out="other")
    assert other["review_sha256"] != first["review_sha256"]
    bad = inspect(tmp_path, other, "--cursor", cursor, history=True, out="other", error=True)
    assert bad["error"]["reason"] == "CURSOR_MISMATCH"
    for flag, value in [("--cursor", cursor), ("--sample", 1)]:
        bad = call(
            tmp_path,
            2,
            "inspect",
            "audit",
            flag,
            value,
            "--previous",
            "audit/previous.json",
            error=True,
        )
        assert bad["error"]["object"] == "--expect"
    wrong = call(
        tmp_path, 2, "inspect", "audit", "--expect", "f" * 64, "--cursor", cursor, error=True
    )
    assert wrong["error"]["reason"] == "EXPECT_MISMATCH"


def reverse_bound_tables(root):
    review = load(root / "review.json")
    evidence = load(root / "evidence.json")
    for name in ("attachments", "explain", "changes", "previous-attachments", "previous-explain"):
        filename = root / (name + ".json")
        doc = load(filename)
        doc["cases"].reverse()
        digest = write(filename, doc)
        field = name.removeprefix("previous-") + "_sha256"
        if name.startswith("previous-"):
            evidence["history"][field] = digest
        else:
            review[field] = digest
            (evidence if name == "changes" else evidence["current"])[field] = digest
    evidence["cases"].reverse()
    review["evidence_sha256"] = write(root / "evidence.json", evidence)
    review["cases"].reverse()
    return write(root / "review.json", review)


def locate(folder, result, name, field):
    ref = result["references"][name]
    n = result["detail"]["sample"]
    assert ref["sample"] == n
    assert ref["sha256"] == sha((folder / name).read_bytes())
    assert field in ref["fields"]
    v = load(folder / name)
    if ref["selector"] == "SAMPLE":
        (v,) = [row for row in v["cases"] if row["sample"] == n]
    elif ref["selector"] == "REPORT_ID":
        key = load(folder / "report.json")["cases"][n - 1]["id"]
        (v,) = [row for row in v["cases"] if row["id"] == key]
    else:
        assert ref["selector"] == "DOCUMENT"
    for token in field[1:].split("/"):
        v = v[int(token) if isinstance(v, list) else token]
    return v


def test_references_follow_original_files_with_shuffled_tables(tmp_path):
    p = fixture(tmp_path, ["N1_pass", "H2_codes", "N7_tie", "N2_overlap"])
    for run in p.runs.values():
        run["cases"].reverse()
    p.suite["cases"].reverse()
    p.prepare()
    first = direct(tmp_path, 2, history=True, extras=("--explain",))
    root = tmp_path / "audit"
    before = pages(tmp_path, first, True)
    pin = reverse_bound_tables(root)
    assert first["review_sha256"] != pin
    assert (
        inspect(tmp_path, first, history=True, error=True)["error"]["reason"] == "EXPECT_MISMATCH"
    )
    new = call(
        tmp_path, 2, "inspect", "audit", "--previous", "audit/previous.json", "--expect", pin
    )
    assert pages(tmp_path, new, True) == before
    for name in ["review", "attachments", "explain", "evidence"]:
        assert load(root / f"{name}.json")["cases"][0]["sample"] == 4
    # The first raw attachment row is #4, not #1. Changes have no sample field.
    assert load(root / "changes.json")["cases"][0]["change"] == "unverified"
    result = inspect(tmp_path, new, "--sample", 4, history=True)
    assert locate(root, result, "attachments.json", "/stages/decoded/cand/reason") == "NOT_DECLARED"
    assert locate(root, result, "evidence.json", "/current/decoded/cand") is None
    assert locate(root, result, "changes.json", "/change") == "unverified"
    assert (
        locate(root, result, "explain.json", "/padding/status") == result["detail"]["padding_trial"]
    )
    result = inspect(tmp_path, new, "--sample", 3, history=True)
    base = "/cases/2/stages/model_input/metrics"
    assert locate(root, result, "report.json", base + "/different_pixels") == 3
    assert locate(root, result, "report.json", base + "/different_elements") == 4
    assert locate(root, result, "report.json", base + "/max_at_xyc") == [0, 1, 2]
    assert locate(root, result, "evidence.json", "/current/model_input/first_over_xyc") == [2, 0, 2]
    assert locate(root, result, "evidence.json", "/current/model_input/cand")["layout"] == "NCHW"
    assert locate(root, result, "changes.json", "/change") == "new"
    assert "analysis.json" not in result["references"]
    # The optional local analysis is outside the inspect binding. A corrupt
    # explain.json must still be rejected even if some local analysis exists.
    (root / "analysis.json").write_bytes(b"private spatial file not verified")
    assert inspect(tmp_path, new, "--sample", 3, history=True) == result
    (root / "explain.json").write_bytes(b"{}")
    error = inspect(tmp_path, new, "--sample", 3, history=True, error=True)["error"]
    assert error["reason"] == "EXPLAIN_MISMATCH"


def test_rejected_inputs_remain_redacted_and_do_not_create_outputs(tmp_path):
    fixture(tmp_path, ["N1_pass"])
    for conflict in ["--json", "--answer", "--answer=2", "--answer=3", "--agent", "--handoff"]:
        call(tmp_path, 2, "compare", *FILES, "-o", "PRIVATE-out", conflict, error=True)
        assert not (tmp_path / "PRIVATE-out").exists()
    for mode in ["compare", "inspect", "recheck", "pair", "diff", "ci"]:
        raw = invoke(2, mode, "--summary=99", "PRIVATE-secret", cwd=tmp_path)
        assert not raw.stderr and b"PRIVATE" not in raw.stdout
        d = json.loads(raw.stdout)
        validate("summary", d)
        assert d["error"]["object"] == "--summary" and d["error"]["reason"] == "UNSUPPORTED_VERSION"
        assert "--answer=3" not in d["next_step"] and "--summary" in d["next_step"]


@pytest.mark.parametrize(
    "file",
    [
        "review.json",
        "report.json",
        "evidence.json",
        "attachments.json",
        "previous.json",
        "changes.json",
    ],
)
def test_torn_archives_fail_closed(tmp_path, file):
    fixture(tmp_path, ["R6"])
    first = direct(tmp_path, 1, history=True)
    f = tmp_path / "audit" / file
    f.write_bytes(f.read_bytes()[:-20])
    problem = inspect(tmp_path, first, "--sample", 1, history=True, error=True)
    assert problem["read_status"] == "ERROR"
    assert problem["error"]["object"] == file


def test_no_raw_case_run_or_file_identifier_is_in_output(tmp_path):
    p = fixture(tmp_path, ["R6"])
    p.suite["cases"][0]["id"] = "PRIVATE-case"
    for side, run in p.runs.items():
        run["run_id"] = "PRIVATE-" + side
        run["cases"][0]["id"] = "PRIVATE-case"
        for stage, meta in run["cases"][0]["stages"].items():
            old = tmp_path / side / meta["file"]
            meta["file"] = f"data/PRIVATE-{stage}.npy"
            old.rename(tmp_path / side / meta["file"])
    p.prepare()
    first = direct(tmp_path, 1, history=True, out="PRIVATE-output")
    doc = inspect(tmp_path, first, "--sample", 1, history=True, out="PRIVATE-output")
    assert doc["deep_argv"][:6] == ["pixelaudit", "inspect", ".", "--answer=3", "--sample", "1"]
    assert doc["review_sha256"] in doc["handoff"]
    assert "/cases/0/stages/model_input/metrics/different_pixels" in doc["handoff"]


def test_pair_recheck_argv_stays_relative_after_sources_are_gone(tmp_path):
    from test_live import LOCAL, producer
    from v6_boundaries import original

    source = tmp_path / "PRIVATE-images"
    source.mkdir()
    image = source / "PRIVATE 照片.png"
    image.write_bytes(original())
    left = producer(tmp_path, "PRIVATE-left")
    right = producer(tmp_path, "PRIVATE-right", "x + np.float32(0.025)")
    p = invoke(
        1,
        "pair",
        "--images",
        source,
        "--width",
        12,
        "--height",
        7,
        "--ref-program",
        left,
        "--cand-program",
        right,
        "-o",
        "PRIVATE-audit",
        "--summary",
        cwd=tmp_path,
        env={**LOCAL, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert not p.stderr and b"PRIVATE" not in p.stdout and len(p.stdout) <= 8192
    d = json.loads(p.stdout)
    validate("summary", d)
    assert d["checks"]["current"] == "LIVE_PAIR" and d["checks"]["history"] == "NONE"
    assert d["mode"] == "input" and d["directory"] == "report"
    assert d["sample_argv"][:6] == ["pixelaudit", "inspect", "report", "--summary", "--sample", "1"]
    for f in (left, right, image):
        f.unlink()
    root = tmp_path / "PRIVATE-audit"
    verified = invoke(1, *d["sample_argv"][1:], cwd=root)
    assert not verified.stderr and b"PRIVATE" not in verified.stdout
    doc = json.loads(verified.stdout)
    validate("summary", doc)
    assert doc["captures_rechecked"] is False and doc["read_status"] == "OK"
    assert doc["detail"]["current"]["stages"][INPUT]["over_tolerance_pixels"] == 84
    assert "previous.json" not in doc["references"]
    assert doc["detail"]["current"]["stages"]["decoded"]["coverage"] == "OUT_OF_SCOPE"
    assert doc["deep_argv"][2] == "."
    old = json.loads(invoke(1, *doc["deep_argv"][1:], cwd=root / "report").stdout)
    assert (
        old["focus"]["items"][0]["current"]["stages"][INPUT]["numeric"]["over_tolerance_pixels"]
        == 84
    )


@pytest.mark.parametrize("member", ["review", "attachments", "evidence", "explain"])
def test_duplicate_ordinal_is_rejected_after_repin(tmp_path, member):
    fixture(tmp_path, ["N1_pass", "R6"])
    direct(tmp_path, 1, extras=("--explain",))
    root = tmp_path / "audit"
    index = load(root / "review.json")
    table = load(root / f"{member}.json")
    table["cases"][0]["sample"] = table["cases"][1]["sample"]
    if member != "review":
        index[member + "_sha256"] = write(root / f"{member}.json", table)
    else:
        index = table
    pin = write(root / "review.json", index)
    error = call(tmp_path, 2, "inspect", "audit", "--expect", pin, error=True)["error"]
    assert error["reason"] == "DUPLICATE_OR_MISSING_SAMPLE"


def test_alternate_history_declarations_do_not_merge_or_leak_into_current_only_view(tmp_path):
    p = fixture(tmp_path, ["R6", "H3_coordinates", "H6_new_id"])
    # Three exactly equal current observations, three independently recorded histories.
    assert [p.item("c", n)["stages"][INPUT]["sha256"] for n in range(3)] == [
        p.item("c")["stages"][INPUT]["sha256"]
    ] * 3
    first = direct(tmp_path, 1, history=True)
    groups = pages(tmp_path, first, history=True)
    assert [expand(g) for g in groups] == [[1], [2], [3]]
    assert groups[0]["previous_max_abs"][INPUT]["max"] == 0
    assert groups[1]["previous_max_abs"][INPUT]["max"] == 0.5 - KNOWN
    assert groups[2]["previous_max_abs"][INPUT]["max"] == INPUT_DELTA["max_abs"]
    now = inspect(tmp_path, first)
    (together,) = pages(tmp_path, now)
    assert expand(together) == [1, 2, 3]
    assert together["change"] is None and "previous_max_abs" not in together
    assert all(i["observed_previous"] is None for i in together["issues"])
    assert not {"previous.json", "changes.json"} & now["references"].keys()
    assert all("/prior" not in k for k in now["references"]["evidence.json"]["fields"])
