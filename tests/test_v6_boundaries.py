"""V6 black-box boundary checks. All truth values come from synthetic inputs."""

import base64
import json
import re
import zlib

import pytest
from test_live import LOCAL, producer
from test_protocol import invoke, load, sha, validate
from v6_boundaries import (
    ARCHIVE,
    CASES,
    CHANNEL,
    EQUAL,
    FILES,
    HISTORY,
    INPUT,
    INPUT_DELTA,
    KNOWN,
    STAGES,
    UNAVAILABLE,
    channel_arrays,
    fixture,
    known_answer,
    original,
)

CODES = {"PASS": 0, "DIFF": 1, "INCOMPLETE": 2, "ERROR": 2}
FRESH = ("recheck", "--previous-run", "prior", *FILES)
SAVED = ("recheck", "--previous", "old/report.json", *FILES)


def call(root, status, *args):
    return invoke(CODES[status], *args, cwd=root, env={**LOCAL, "PYTHONDONTWRITEBYTECODE": "1"})


def answer(root, status, *args, out="audit"):
    command = args[0]
    output = () if command in ("diff", "inspect") else ("-o", out)
    p = call(root, status, *args, "--answer=3", *output)
    assert len(p.stdout.splitlines()) == 1
    for token in (str(root), "item-0001", "data/", "ignored child stdout"):
        assert token.encode() not in p.stdout + p.stderr
    doc = json.loads(p.stdout)
    assert doc["format"] == "pixelaudit.answer/3" and doc["command"] == command
    assert doc["redacted"] is True
    assert doc["status"] == status and doc["exit_code"] == CODES[status]
    assert doc["operation_status"] == ("ERROR" if status == "ERROR" else "OK")
    validate("answer-v3", doc)
    if status == "ERROR":
        assert doc["decision"] == "HOLD" and doc["checks"]["build"] == "NOT_VERIFIED"
        assert not doc.keys() & {"summary", "focus", "review_sha256", "changes"}
        assert doc["error"]["reason"] and doc["next_step"]
        assert doc["error"]["can_continue"] is False
        return doc
    if command == "diff":
        return doc
    for check in ("within_side_continuity", "model_effect", "propagation"):
        assert doc["checks"][check] == "NOT_CHECKED"
    summary = doc["summary"]
    assert summary["total"] == (
        summary["passed"]
        + summary["incomplete"]
        + summary["confirmed_diff"]
        - summary["incomplete_with_diff"]
    )
    if command == "inspect":
        assert doc["captures_rechecked"] is False and doc["read_status"] == "OK"
        assert doc["checks"]["archive"] == "VERIFIED"
        assert doc["expectation"] == "MATCH"
    else:
        assert doc["checks"]["archive"] == "NOT_RUN"
        directory = root / out
        if command == "pair":
            directory /= "report"
        for name in ("report", "review", "evidence") + (
            ("previous", "changes") if command == "recheck" else ()
        ):
            assert doc[name + "_sha256"] == sha((directory / (name + ".json")).read_bytes())
    return doc


def read(root, direct, *options, directory="audit", history=False, status=None):
    old = ("--previous", directory + "/previous.json") if history else ()
    return answer(
        root,
        status or direct["status"],
        "inspect",
        directory,
        "--expect",
        direct["review_sha256"],
        *old,
        *(options or ("--all",)),
    )


def numeric(actual, expected):
    assert {k: actual[k] for k in expected} == expected
    if expected == UNAVAILABLE:
        assert any(v for k, v in actual.items() if "reason" in k)


def verify_case(name, row):
    truth = CASES[name]
    current = row["current"]
    for field in ("status", "final_input", "first_numeric", "first_contract"):
        assert current[field] == truth[field], (name, field)
    stages = current["stages"]
    assert set(stages) == set(STAGES)
    model = stages[INPUT]
    assert model["status"] == truth["final_input"]
    for side in ("ref", "cand"):
        key = side + "_codes"
        assert model[key] == truth.get(key, [])
    numeric(model["numeric"], truth[INPUT])
    if truth[INPUT] != UNAVAILABLE:
        assert model["coverage"] == "REQUIRED_CHECKED"
        assert model["semantics"] == "COMPARABLE"
        for side in ("ref", "cand"):
            rules = model["rules"][side]
            expected = "CONFLICT" if name == "R1" else "COMPLIANT"
            assert rules["status"] == rules["range"] == expected
            for field in ("dtype", "layout", "channels", "shape"):
                assert rules[field] == "COMPLIANT"
    if "decoded" in truth:
        numeric(stages["decoded"]["numeric"], truth["decoded"])
    if "missing" in truth:
        assert stages["decoded"]["coverage"] == "REQUIRED_MISSING"
        assert any(
            g["stage"] == "decoded"
            and g["side"] == truth["missing"]
            and g["reason"] == "NOT_DECLARED"
            for g in row["gaps"]
        )
    if name == "R3":
        assert stages["resized"]["coverage"] == "OPTIONAL_SKIPPED"
        assert stages["resized"]["status"] == "SKIP"
        numeric(stages["resized"]["numeric"], UNAVAILABLE)
    if name == "N3_source":
        assert any(g["reason"] == truth["gap"] for g in row["gaps"])
        for stage in stages.values():
            numeric(stage["numeric"], UNAVAILABLE)
    if name == "N5_shape":
        assert model["rules"]["cand"]["shape"] == "CONFLICT"
        assert model["rules"]["ref"]["shape"] == "COMPLIANT"


@pytest.mark.parametrize("name", CASES)
def test_pairwise_facts_and_verified_readback(tmp_path, name):
    p = fixture(tmp_path, [name])
    spec = CASES[name]
    if "wrong_vs_known" in spec:
        assert known_answer(p) == spec["wrong_vs_known"]
    direct = answer(tmp_path, spec["status"], "compare", *FILES)
    assert direct["decision"] == ("SYNTHETIC_ONLY" if spec["status"] == "PASS" else "HOLD")
    assert direct["checks"]["history"] == "NONE" and direct["scope"] == "synthetic"
    (row,) = direct["focus"]["items"]
    assert row["sample"] == 1 and "previous" not in row and "change" not in row
    verify_case(name, row)
    assert read(tmp_path, direct)["focus"]["items"] == [row]
    assert read(tmp_path, direct, "--sample", 1)["focus"]["items"] == [row]
    if name == "R1":
        paths = [s + "/" + p.item(s)["stages"][INPUT]["file"] for s in ("r", "c")]
        raw = answer(tmp_path, spec["raw_diff"], "diff", *paths)
        numeric(raw["numeric"], EQUAL)
        assert sorted((i["side"], i["code"]) for i in row["issues"]) == [
            ("cand", "RANGE"),
            ("ref", "RANGE"),
        ]
        # Existing clients still see the deliberately masked range fields in v2.
        legacy = call(tmp_path, "DIFF", "compare", *FILES, "--answer=2", "-o", "old")
        older = json.loads(legacy.stdout)
        validate("answer-v2", older)
        assert older["focus"]["items"][0]["current"][INPUT]["max_abs"] is None
        assert older["report_sha256"] == direct["report_sha256"]
    if name == "R3":
        assert direct["comparable"]["resized"] == 0
        assert direct["skipped"]["resized"] == spec["skipped_resized"]
    if name == "N2_overlap":
        assert direct["summary"] == dict(
            total=1, passed=0, incomplete=1, confirmed_diff=1, incomplete_with_diff=1, input_diff=1
        )
    if name == "N3_source":
        assert not any(direct["comparable"].values())


@pytest.mark.parametrize("name", HISTORY)
def test_problem_keys_and_sample_history(tmp_path, name):
    p = fixture(tmp_path, [name])
    if name == "H6_new_id":
        old = p.runs["prior"]
        assert old["run_id"] != p.runs["c"]["run_id"]
        assert old | {"run_id": p.runs["c"]["run_id"]} == p.runs["c"]
    if name in ("H4_report", "R6"):
        answer(tmp_path, "DIFF", "compare", *FILES[:-1], "prior", out="old")
    for args, dest in ([(FRESH, "audit")] if name != "H4_report" else []) + (
        [(SAVED, "saved")] if name in ("H4_report", "R6") else []
    ):
        mode = "REPORT_ONLY" if args == SAVED else "RECOMPUTED"
        doc = answer(tmp_path, "DIFF", *args, out=dest)
        assert doc["checks"]["history"] == mode
        assert doc["changes"]["persistent"] == 1
        (row,) = doc["focus"]["items"]
        assert row["change"] == "persistent"
        assert row["previous"]["status"] == row["current"]["status"] == "DIFF"
        assert all(issue["stage"] == INPUT for issue in row["issues"])
        assert sorted((i["side"], i["code"], i["change"]) for i in row["issues"]) == sorted(
            HISTORY[name]
        )
        previous, current = [row[k]["stages"][INPUT] for k in ("previous", "current")]
        if name in ("H1_sides", "H4_report"):
            assert current["semantics"] == "NOT_COMPARABLE"
            numeric(current["numeric"], EQUAL)
        if name == "H3_coordinates":
            assert previous["numeric"]["max_at_xyc"] == [8, 4, 2]
            assert previous["numeric"]["max_abs"] == 0.5 - KNOWN
            numeric(current["numeric"], INPUT_DELTA)
        if name == "R6":
            assert previous["cand_codes"] == ["ABI"] and current["codes"] == ["VALUE"]
            numeric(current["numeric"], INPUT_DELTA)
        if mode == "REPORT_ONLY":
            assert previous["rules"]["cand"]["declared"] is None
            assert previous["numeric"]["nonzero_elements"] is None
            assert all(i["field"] is None for i in row["issues"] if i["code"] == "ABI")
        else:
            assert all(i["field"] == "channels" for i in row["issues"] if i["code"] == "ABI")
        verified = read(tmp_path, doc, directory=dest, history=True)
        assert verified["checks"]["history"] == mode and verified["focus"]["items"] == [row]


@pytest.mark.parametrize("name", ARCHIVE)
def test_history_omission_and_modified_members(tmp_path, name):
    fixture(tmp_path, ["R6"])
    doc = answer(tmp_path, "DIFF", *FRESH)
    status = ARCHIVE[name]["status"]
    if name == "N8_without_previous":
        partial = read(tmp_path, doc, status=status)
        assert partial["checks"]["history"] == ARCHIVE[name]["history"]
        assert "changes" not in partial and "baseline" not in partial
        (row,) = partial["focus"]["items"]
        assert "change" not in row and "previous" not in row
        assert row["current"] == doc["focus"]["items"][0]["current"]
        assert "BGR" not in json.dumps(row["issues"])
        assert [(i["code"], i["change"]) for i in row["issues"]] == [("VALUE", "OBSERVED")]
        return
    if name == "N8_missing_member":
        (tmp_path / "audit/previous.json").unlink()
    else:
        path = tmp_path / "audit/report.json"
        path.write_bytes(path.read_bytes() + b" ")
    for history in (True, False):
        broken = read(tmp_path, doc, history=history, status=status)
        assert broken["exit_code"] == ARCHIVE[name]["exit_code"]


@pytest.mark.parametrize("name", CHANNEL)
def test_flat_channel_reversal_and_green_outlier(tmp_path, name):
    spec = CHANNEL[name]
    residual = channel_arrays(tmp_path, spec["green"])
    assert residual == spec["residual"]
    cmd = ("diff", "a.npy", "b.npy")
    legacy = json.loads(call(tmp_path, spec["status"], *cmd, "--agent").stdout)
    assert legacy["compatible_candidate_orders"] == spec["orders"]
    doc = answer(tmp_path, spec["status"], *cmd)
    assert doc["numeric"]["over_tolerance_elements"] == 2 * 640**2 + residual
    assert doc["numeric"]["over_tolerance_pixels"] == 640**2
    assert doc["numeric"]["max_abs"] == 255
    assert doc["numeric"]["max_at_xyc"] == [0, 0, 0]
    trial = doc["channel_trial"]
    assert trial["status"] == "ABSTAIN" and trial["reason"] == "LOW_TEXTURE"
    assert trial["candidate_order"] is None and trial["diagnostic_only"] is True
    (reverse,) = [r for r in trial["orders"] if r["order"] == [2, 1, 0]]
    assert reverse["nonzero_elements"] == reverse["over_tolerance_elements"] == residual
    assert reverse["max_at_xyc"] == ([0, 0, 1] if residual else None)


def unpack_page(path):
    (payload,) = re.findall(
        r'<script id="payload" type="application/json">(.*?)</script>', path.read_text(), re.S
    )
    (view,) = json.loads(payload)
    return view, json.loads(zlib.decompress(base64.b64decode(view["answer3_zlib"], validate=True)))


def check_reported_facts(raw, row):
    current = row["current"]
    for k in ("status", "first_diff", "final_input"):
        assert current[k] == raw[k]
    for name in STAGES:
        left, right = raw["stages"][name], current["stages"][name]
        for field in ("status", "codes", "ref_codes", "cand_codes"):
            assert left[field] == right[field]
        metrics = left.get("metrics")
        if metrics is None:
            numeric(right["numeric"], UNAVAILABLE)
        else:
            for source, dest in (
                ("different_elements", "over_tolerance_elements"),
                ("different_pixels", "over_tolerance_pixels"),
                ("max_abs", "max_abs"),
                ("max_at_xyc", "max_at_xyc"),
            ):
                assert metrics[source] == right["numeric"][dest]


def test_common_batch_in_terminal_agent_html_handoff_and_archive(tmp_path):
    names = list(CASES)
    pair = fixture(tmp_path, names)
    pair.runs["c"]["cases"].reverse()
    pair.prepare()
    status = "INCOMPLETE"
    cmd = ("compare", *FILES)
    expected = dict(
        total=14, passed=4, incomplete=3, confirmed_diff=8, incomplete_with_diff=1, input_diff=7
    )
    direct = answer(tmp_path, status, *cmd)
    assert direct["summary"] == expected
    all_doc = read(tmp_path, direct)
    rows = all_doc["focus"]["items"]
    assert [r["sample"] for r in rows] == list(range(1, len(names) + 1))
    for name, row in zip(names, rows, strict=True):
        verify_case(name, row)
    seen = []
    page = direct["focus"]
    while True:
        assert page["items"] and page["total"] == len(names)
        assert page["returned"] == len(page["items"])
        seen.extend(page["items"])
        assert page["remaining"] == len(names) - len(seen)
        if not page["remaining"]:
            assert page["next_after"] is None
            break
        assert page["next_after"] == len(seen)
        page = read(tmp_path, direct, "--after", page["next_after"])["focus"]
    assert seen == rows
    # The legacy wire formats have different visibility. Compare only facts they carry.
    report = call(tmp_path, status, *cmd, "--json", "-o", "json").stdout
    assert sha(report) == direct["report_sha256"]
    raw_doc = json.loads(report)
    validate("report", raw_doc)
    for raw, row in zip(raw_doc["cases"], rows, strict=True):
        check_reported_facts(raw, row)
    for ver, flag, schema in (("1", "--answer", "answer"), ("2", "--answer=2", "answer-v2")):
        legacy = json.loads(call(tmp_path, status, *cmd, flag, "-o", "legacy-" + ver).stdout)
        validate(schema, legacy)
        assert legacy["format"] == "pixelaudit.answer/" + ver
        for field in ("status", "decision", "summary", "skipped", "comparable", "report_sha256"):
            assert legacy[field] == direct[field]
    agent = json.loads(call(tmp_path, status, *cmd, "--agent", "-o", "agent").stdout)
    assert agent["summary"] == expected and agent["report_sha256"] == sha(report)
    for short in agent["cases"]:
        check_reported_facts(short, rows[short["sample"] - 1])
    result = call(tmp_path, status, *cmd, "-o", "page")
    assert b"INCOMPLETE" in result.stdout + result.stderr
    payload, embedded = unpack_page(tmp_path / "page/index.html")
    assert payload["agent"] == agent
    assert embedded["summary"] == expected and embedded["report_sha256"] == sha(report)
    assert embedded["focus"]["items"] == rows
    assert embedded["review_sha256"] == sha((tmp_path / "page/review.json").read_bytes())
    assert read(tmp_path, embedded, directory="page")["focus"]["items"] == rows
    handoff = call(tmp_path, status, *cmd, "--handoff", "-o", "packet")
    assert (tmp_path / "packet/PixelAudit.md").read_bytes() == handoff.stdout
    pin = sha((tmp_path / "packet/review.json").read_bytes())
    checked = json.loads(
        call(tmp_path, status, "inspect", "packet", "--expect", pin, "--agent", "--all").stdout
    )
    assert checked["read_status"] == "OK" and checked["captures_rechecked"] is False
    assert checked["brief_status"] == checked["integrity"] == checked["expectation"] == "MATCH"
    assert checked["report_sha256"] == sha(report) and checked["summary"] == expected
    for raw, row in zip(checked["cases"], rows, strict=True):
        check_reported_facts(raw, row)


def test_formal_live_pair_cannot_prove_within_side_continuity(tmp_path):
    # Two local synthetic producers both replace all 252 required values with zero.
    images = tmp_path / "images"
    images.mkdir()
    (images / "constant.png").write_bytes(original())
    a, b = [producer(tmp_path, name, "np.zeros_like(x)") for name in ("left", "right")]
    current = answer(
        tmp_path,
        "PASS",
        "pair",
        "--images",
        "images",
        "--width",
        "12",
        "--height",
        "7",
        "--full",
        "--ref-program",
        a,
        "--cand-program",
        b,
    )
    assert current["checks"]["current"] == "LIVE_PAIR"
    assert current["checks"]["build"] == "NOT_VERIFIED"
    (row,) = current["focus"]["items"]
    verify_case("R2", row)
    # Inspect solely from committed evidence, after the original and programs are gone.
    for f in (images / "constant.png", a, b):
        f.unlink()
    verified = read(tmp_path, current, directory="audit/report")
    assert verified["focus"]["items"] == [row]


def test_no_false_resolution_when_current_has_no_required_input(tmp_path):
    p = fixture(tmp_path, ["R6"])
    del p.item()["stages"][INPUT]
    p.prepare()
    current = answer(tmp_path, "INCOMPLETE", *FRESH)
    (row,) = current["focus"]["items"]
    assert row["change"] == "unverified"
    assert row["current"]["final_input"] == "INCOMPLETE"
    numeric(row["current"]["stages"][INPUT]["numeric"], UNAVAILABLE)
    assert any(i["change"] == "UNVERIFIED" and i["code"] == "ABI" for i in row["issues"])
    assert all(i["change"] != "NO_LONGER_OBSERVED" for i in row["issues"])
    assert read(tmp_path, current, history=True)["focus"]["items"] == [row]


def test_recomputed_and_report_only_histories_never_mix_field_identities(tmp_path):
    p = fixture(tmp_path, ["H4_report", "R6", "H3_coordinates"])
    p.runs["prior"]["cases"].reverse()
    p.prepare()
    answer(tmp_path, "DIFF", "compare", *FILES[:-1], "prior", out="old")
    for command, directory, mode in (
        (FRESH, "fresh", "RECOMPUTED"),
        (SAVED, "saved", "REPORT_ONLY"),
    ):
        call(tmp_path, "DIFF", *command, "-o", directory)
        _, embedded = unpack_page(tmp_path / directory / "index.html")
        checked = read(tmp_path, embedded, history=True, directory=directory)
        assert checked["checks"]["history"] == embedded["checks"]["history"] == mode
        rows = embedded["focus"]["items"]
        assert rows == checked["focus"]["items"]
        assert [r["sample"] for r in rows] == [1, 2, 3]
        first, second, third = rows
        keys = {(i["field"], i["change"]) for i in first["issues"] if i["code"] == "ABI"}
        if mode == "REPORT_ONLY":
            assert keys == {(None, "PERSISTENT")}
        else:
            assert keys == {("dtype", "NO_LONGER_OBSERVED"), ("channels", "NEW")}
        assert sorted((i["side"], i["code"], i["change"]) for i in second["issues"]) == sorted(
            HISTORY["R6"]
        )
        assert (
            sorted((i["side"], i["code"], i["change"]) for i in third["issues"])
            == HISTORY["H3_coordinates"]
        )
        assert load(tmp_path / directory / "changes.json")["cases"][1]["change"] == "persistent"
