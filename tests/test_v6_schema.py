"""Public answer/3 conformance checks using local synthetic records and raw JSON bytes."""

import json
from copy import deepcopy

import numpy as np
import pytest
from jsonschema import Draft202012Validator
from test_live import LOCAL
from test_protocol import ROOT, Pair, invoke, load, sha
from v55_contract import FILES, FRESH, SAVED, save_prior

SCHEMA = Draft202012Validator(load(ROOT / "contracts/answer-v3.schema.json"))
TAG = "lot629-"
REF, OLD, NOW = [91, 121, 151], [81, 119, 161], [92, 122, 152]
HISTORY = ("--previous", "previous.json")
ROW = "focus.items.0."
STAGE = ROW + "current.stages.letterbox."
MISSING = object()


def answer(root, code, command, *args):
    result = invoke(code, command, *args, "--answer=3", cwd=root, env=LOCAL)
    assert result.stdout.endswith(b"\n") and result.stdout.count(b"\n") == 1
    doc = json.loads(result.stdout, parse_constant=pytest.fail)
    # Check decoded strings as well as both streams. An escaped identifier is still private.
    wire = result.stdout.decode() + result.stderr.decode()
    clear = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    for private in (TAG, str(root), "data/", ".npy", "fill_bgr", "sensitive55-"):
        assert private not in wire and private not in clear
    for color in (REF, OLD, NOW):
        assert json.dumps(color, separators=(",", ":")) not in clear
    SCHEMA.validate(doc)
    assert doc["command"] == command and doc["exit_code"] == code
    if doc.get("focus", {}).get("selection") == "page":
        assert len(result.stdout) <= 48 * 1024
    return doc


def rejects(doc, *edits):
    """Change one field at a time in a previously validated real answer."""
    for path, value in edits:
        bad = node = deepcopy(doc)
        *parents, key = path.split(".")
        for part in parents:
            node = node[int(part)] if isinstance(node, list) else node[part]
        if value is MISSING:
            del node[key]
        else:
            node[key] = value
        assert not SCHEMA.is_valid(bad), path


def padded_records(root):
    p = Pair(root, [f"{TAG}sample-{i}" for i in range(1, 10)])
    p.suite.update(kind="synthetic", suite_id=TAG + "suite")
    p.policy["policy_id"] = TAG + "policy"

    def canvas(color):
        pixels = p.image()
        pixels[[0, -1]] = color
        return pixels

    for side, color in (("r", REF), ("c", OLD)):
        run = p.runs[side]
        run["run_id"] = TAG + side
        run["producer"].update(kind="synthetic", name=TAG + "producer-" + side)
        for item in run["cases"]:
            item["geometry"].update(resized_wh=[5, 2], pad_ltrb=[0, 1, 0, 1], evidence="synthetic")
        p.put(side, "resized", p.image()[1:-1])
        p.put(side, "letterbox", canvas(color))
    save_prior(p)
    # Eight current samples pass. Only the last report row differs, on both borders.
    p.put("c", "letterbox", canvas(REF))
    p.put("c", "letterbox", canvas(NOW), index=8)
    p.runs["c"]["cases"].reverse()
    p.prepare()


@pytest.fixture(scope="module")
def packets(tmp_path_factory):
    Draft202012Validator.check_schema(SCHEMA.schema)
    root = tmp_path_factory.mktemp(TAG + "records")
    padded_records(root)
    old = answer(root, 1, "compare", *FILES[:-1], "prior", "-o", "old")
    data = {}
    for mode, args in (
        ("NONE", ("compare", *FILES)),
        ("RECOMPUTED", FRESH),
        ("REPORT_ONLY", SAVED),
    ):
        folder = root / (TAG + "归档 " + mode)
        direct = answer(root, 1, *args, "-o", folder)
        assert direct["checks"]["history"] == mode
        assert direct["summary"] == dict(
            total=9, passed=8, incomplete=0, confirmed_diff=1, input_diff=0, incomplete_with_diff=0
        )
        members = ["review", "report", "evidence"]
        if mode != "NONE":
            members.extend(["previous", "changes"])
            assert direct["previous_sha256"] == old["report_sha256"]
        pins = {name + "_sha256": sha((folder / (name + ".json")).read_bytes()) for name in members}
        assert pins.items() <= direct.items()
        assert load(folder / "review.json")["evidence_sha256"] == pins["evidence_sha256"]
        opts = ("--expect", pins["review_sha256"], *(HISTORY if mode != "NONE" else ()))
        data[mode] = folder, direct, opts
    assert len({doc["report_sha256"] for _, doc, _ in data.values()}) == 1
    return data


@pytest.mark.parametrize("mode", ["NONE", "RECOMPUTED", "REPORT_ONLY"])
def test_pages_reconstruct_the_same_pinned_batch_including_successes(packets, mode):
    folder, direct, opts = packets[mode]
    full = answer(folder, 1, "inspect", ".", "--all", *opts)
    assert full["expectation"] == "MATCH" and full["captures_rechecked"] is False
    assert full["checks"] == direct["checks"] | {"archive": "VERIFIED"}
    assert full["focus"]["selection"] == "all" and full["local_only"]
    assert [r["sample"] for r in full["focus"]["items"]] == list(range(1, 10))
    assert [t["sample"] for t in full["padding_trials"]] == list(range(1, 10))
    assert all(row["current"]["status"] == "PASS" for row in direct["focus"]["items"])
    shared = {k: v for k, v in direct.items() if k.endswith("_sha256") or k == "summary"}
    assert shared.items() <= full.items()
    page = direct
    start = 0
    while True:
        focus = page["focus"]
        end = start + len(focus["items"])
        assert shared.items() <= page.items()
        assert focus["before"] == start and focus["returned"] == end - start
        assert start < end <= 9 and focus["total"] == 9 and focus["remaining"] == 9 - end
        assert focus["items"] == full["focus"]["items"][start:end]
        assert page["padding_trials"] == full["padding_trials"][start:end]
        if end == 9:
            assert focus["next_after"] is None and "next_argv" not in focus
            break
        assert focus["next_after"] == end
        assert focus["next_argv"] == [
            "pixelaudit",
            "inspect",
            ".",
            "--answer=3",
            "--after",
            str(end),
            *opts,
        ]
        page = answer(folder, 1, "inspect", ".", "--after", end, *opts)
        start = end
    one = answer(folder, 1, "inspect", ".", "--sample", 9, *opts)
    assert shared.items() <= one.items()
    assert one["focus"]["items"] == full["focus"]["items"][-1:]
    assert one["padding_trials"] == full["padding_trials"][-1:]
    trial = one["padding_trials"][0]
    assert trial["current"]["regions"]["bottom"]["max_abs"] == 1
    before = packets["RECOMPUTED"][1]["padding_trials"][0]["previous"]
    if mode == "RECOMPUTED":
        assert trial["previous"] == before
        assert before["regions"]["bottom"]["max_abs"] == 10
        for name, value in (("explain", NOW), ("previous-explain", OLD)):
            # Ensure the redaction probe actually had private values to hide.
            raw = load(folder / f"{name}.json")["cases"][8]["padding"]
            assert (raw["ref_fill_bgr"], raw["cand_fill_bgr"]) == (REF, value)
    else:
        assert trial["previous"] is None
        rejects(one, ("padding_trials.0.previous", before))
    if mode == "REPORT_ONLY":
        numeric = one["focus"]["items"][0]["previous"]["stages"]["letterbox"]["numeric"]
        assert numeric["first_over_xyc"] is numeric["nonzero_elements"] is None
        assert numeric["first_over_reason"] == numeric["nonzero_reason"] == "NOT_RECORDED"


def test_current_trial_and_recomputed_trial_have_independent_availability(packets, tmp_path):
    root = packets["RECOMPUTED"][0].parent
    invoke(1, *FRESH, "-o", tmp_path / "plain", cwd=root, env=LOCAL)
    doc = answer(tmp_path / "plain", 1, "inspect", ".", "--sample", 9, *HISTORY)
    assert doc["checks"]["trials"] == "NOT_RUN" and doc["expectation"] == "NOT_PROVIDED"
    (trial,) = doc["padding_trials"]
    assert trial["current"] is None and trial["previous"]["status"] == "FILL_ONLY"
    rejects(doc, ("padding_trials.0.current", trial["previous"]))


def test_omitted_history_cannot_be_recovered_from_a_cursor_or_padding(packets):
    folder, direct, opts = packets["RECOMPUTED"]
    partial = answer(folder, 1, "inspect", ".", *opts[:2])
    assert partial["checks"]["history"] == "UNVERIFIED"
    assert not partial.keys() & {"changes", "previous_sha256", "changes_sha256", "baseline"}
    focus = partial["focus"]
    assert focus["remaining"] and focus["restart_with_previous"] is True
    assert focus["next_after"] is None and "next_argv" not in focus
    assert all(t["previous"] is None for t in partial["padding_trials"])
    assert all("previous" not in r and "change" not in r for r in focus["items"])
    rejects(
        partial,
        ("padding_trials.0.previous", direct["padding_trials"][0]["previous"]),
        ("focus", packets["NONE"][1]["focus"]),
    )
    for mode, length in (("NONE", 8), ("RECOMPUTED", 10)):
        page = packets[mode][1]
        argv = page["focus"]["next_argv"]
        assert len(argv) == length
        wrong = argv[:8] if length == 10 else [*argv, *HISTORY]
        rejects(page, ("focus.next_argv", wrong), ("focus.next_argv", [*argv, "--all"]))


def test_invalid_queries_and_missing_old_member_are_closed_errors(packets, tmp_path):
    folder, doc, opts = packets["RECOMPUTED"]
    after = ("--after", doc["focus"]["next_after"])
    for reason, args in (
        ("INVALID_ARGUMENT", (*after, *HISTORY)),
        ("HISTORY_REQUIRED", (*after, *opts[:2])),
        ("CURSOR_RANGE", ("--after", 9, *opts)),
        ("SAMPLE_RANGE", ("--sample", 0, *opts)),
        ("INVALID_ARGUMENT", ("--sample", 1, "--all")),
        ("EXPECT_MISMATCH", ("--expect", doc["report_sha256"], *HISTORY)),
        ("PREVIOUS_MISMATCH", ("--previous", TAG + "missing.json")),
    ):
        err = answer(folder, 2, "inspect", ".", *args)
        assert err["error"]["reason"] == reason and err["error"]["can_continue"] is False
        assert err["read_status"] == err["operation_status"] == err["status"] == "ERROR"
        assert not err.keys() & {"summary", "focus", "padding_trials", "review_sha256"}
    rejects(
        err, ("read_status", MISSING), ("error.can_continue", True), ("summary", doc["summary"])
    )
    for member in folder.glob("*.json"):
        if member.name != "previous.json":
            (tmp_path / member.name).write_bytes(member.read_bytes())
    broken = answer(tmp_path, 2, "inspect", ".", "--sample", 1, *opts[:2])
    assert broken["error"]["reason"] == "PREVIOUS_MISMATCH"


def test_schema_rejects_contradictory_stages_history_and_invalid_dimensions(packets):
    folder, _, opts = packets["RECOMPUTED"]
    doc = answer(folder, 1, "inspect", ".", "--sample", 9, *opts)
    num = doc["focus"]["items"][0]["current"]["stages"]["letterbox"]["numeric"]
    rejects(
        doc,
        ("format", "pixelaudit.answer/2"),
        ("exit_code", 0),
        ("decision", "PASS_IN_SCOPE"),
        ("summary.confirmed_diff", 0),
        ("checks.archive", "NOT_RUN"),
        ("checks.trials", "NOT_RUN"),
        ("review_sha256", "A" * 64),
        ("evidence_sha256", "a" * 64 + "\n"),
        ("previous_sha256", MISSING),
        ("focus.total", 9),
        (ROW + "sample", True),
        (ROW + "previous", MISSING),
        (ROW + "current.final_input", "DIFF"),
        (ROW + "current.stages.decoded.ref_codes", ["RANGE"]),
        (ROW + "issues.0.observed_previous", False),
        (ROW + "issues.0.field", "layout"),
        (
            ROW + "issues",
            [
                dict(
                    doc["focus"]["items"][0]["issues"][0], change="OBSERVED", observed_previous=None
                )
            ],
        ),
        (STAGE + "coverage", "UNCHECKED"),
        (STAGE + "rules.ref.declared.path", "local"),
        (STAGE + "rules.cand.declared.shape", [4, 8193, 3]),
        (STAGE + "numeric.source", "PREVIOUS_REPORT"),
        (STAGE + "numeric.max_at_xyc", [0, 8192, 0]),
        (STAGE + "numeric.first_over_xyc", [0, 0, 3]),
        (STAGE + "numeric.nonzero_elements", 0),
        (STAGE + "numeric.mean_abs", 0),
        (STAGE + "numeric", dict(num, nonzero_elements=None, nonzero_source=None)),
        ("padding_trials.0.previous.regions.top.cand_fill_bgr", OLD),
    )


def test_diff_schema_prevents_promoting_an_abstention_or_inventing_metrics(tmp_path):
    a = np.full((4, 5, 3), REF, dtype="uint8")
    b = a[:, :, ::-1].copy()
    b[1, 2, 1] += 1
    np.save(tmp_path / "a.npy", a)
    np.save(tmp_path / "b.npy", b)
    args = ("diff", "a.npy", "b.npy")
    doc = answer(tmp_path, 1, *args)
    trial = doc["channel_trial"]
    assert trial["status"] == "ABSTAIN" and trial["candidate_order"] is None
    assert trial["best_order"] == [2, 1, 0] and trial["orders"][-1]["max_at_xyc"] == [2, 1, 1]
    rejects(
        doc,
        ("ref.sha256", "0" * 63),
        ("numeric.source", "REPORT"),
        ("channel_trial.diagnostic_only", False),
        ("channel_trial.candidate_order", [2, 1, 0]),
        ("channel_trial.reason", "SHAPE_MISMATCH"),
        ("channel_trial.orders", trial["orders"][:-1]),
        ("channel_trial.orders.0.order", [2, 1, 0]),
        ("channel_trial.orders.5.first_over_xyc", None),
        ("channel_trial.residual_spatial.regions.0.max_at_xyc", [-1, 1, 1]),
    )
    np.save(tmp_path / "b.npy", b[:, :-1])
    missing = answer(tmp_path, 1, *args)
    assert missing["numeric"]["relation"] == missing["channel_trial"]["status"] == "UNAVAILABLE"
    rejects(missing, ("numeric.max_abs", 0), ("channel_trial.orders", trial["orders"]))


@pytest.mark.parametrize(
    "mode,member",
    [
        ("REPORT_ONLY", "previous.json"),
        ("RECOMPUTED", "previous.json"),
        ("RECOMPUTED", "previous-attachments.json"),
        ("RECOMPUTED", "previous-explain.json"),
    ],
)
@pytest.mark.parametrize("alter", ["missing", "changed"])
def test_damaged_history_member_cannot_be_replaced_with_a_flag(
    packets, tmp_path, mode, member, alter
):
    folder, doc, opts = packets[mode]
    for src in folder.glob("*.json"):
        if src.name != member:
            (tmp_path / src.name).write_bytes(src.read_bytes())
    if alter == "changed":
        (tmp_path / member).write_bytes(b"{}")
    for args in ((), HISTORY, ("--previous", folder / "previous.json")):
        failed = answer(tmp_path, 2, "inspect", ".", *opts[:2], *args)
        assert failed["error"] == {
            "reason": "PREVIOUS_MISMATCH",
            "code": "PREVIOUS_MISMATCH",
            "object": member,
            "can_continue": False,
        }
        assert "完整" in failed["next_step"] and "独立摘要" in failed["next_step"]
        assert failed["checks"]["history"] == "UNVERIFIED"
        for flag in ("--agent", "--answer=2"):
            proc = invoke(2, "inspect", ".", flag, *opts[:2], *args, cwd=tmp_path, env=LOCAL)
            legacy = json.loads(proc.stdout)
            assert legacy["error"]["code"] == "PREVIOUS_MISMATCH"
            assert legacy["error"].get("next_step", legacy.get("next_step")) == failed["next_step"]
    wrong = answer(folder, 2, "inspect", ".", "--previous", TAG + "external.json")
    assert wrong["error"]["object"] == "--previous"
    assert "--previous" in wrong["next_step"]
    restored = answer(folder, 1, "inspect", ".", *opts)
    assert restored["review_sha256"] == doc["review_sha256"]
    assert restored["checks"]["history"] == mode


def test_portable_brief_with_unexpected_old_member_is_not_an_argument_error(packets, tmp_path):
    folder, _, _ = packets["NONE"]
    old = packets["RECOMPUTED"][0] / "previous.json"
    invoke(
        1, "compare", *FILES, "--handoff", "-o", tmp_path / "packet", cwd=folder.parent, env=LOCAL
    )
    packet = tmp_path / "packet"
    assert (packet / "PixelAudit.md").is_file()
    err = answer(packet, 2, "inspect", ".", "--previous", old)
    assert err["error"]["object"] == "--previous"
    (packet / "previous.json").write_bytes(old.read_bytes())
    err = answer(packet, 2, "inspect", ".")
    assert err["error"]["reason"] == "UNEXPECTED_PREVIOUS"
    assert err["error"]["object"] == "previous.json"
    assert "完整" in err["next_step"] and "独立摘要" in err["next_step"]


@pytest.mark.parametrize("history", [False, True])
@pytest.mark.parametrize("profile", ["all_stages", "multiple_declarations", "mixed"])
def test_v1_legacy_line_budget_and_inspect_are_both_binding(tmp_path, history, profile):
    from test_protocol import validate

    n = 48
    pair = Pair(tmp_path, [f"{TAG}private-{i:03d}" for i in range(n)])
    save_prior(pair)
    for i in range(n):
        for stage in ("decoded", "resized", "letterbox", "model_input"):
            data = pair.tensor(0.12345679) if stage == "model_input" else pair.image(209)
            pair.put("c", stage, data, index=i)
            if profile == "multiple_declarations":
                for side in ("r", "c"):
                    pair.item(side, i)["stages"][stage]["channels"] = (
                        "BGR" if stage == "model_input" else "RGB"
                    )
        if profile == "mixed" and (i + 1) % 3 == 0:
            del pair.item("c", i)["stages"]["decoded"]
    pair.prepare()
    code = 2 if profile == "mixed" else 1
    cmd = FRESH if history else ("compare", *FILES)
    proc = invoke(code, *cmd, "--answer", "-o", "audit", cwd=tmp_path, env=LOCAL)
    assert (
        len(proc.stdout) <= 4096 and proc.stdout.endswith(b"\n") and proc.stdout.count(b"\n") == 1
    )
    doc = json.loads(proc.stdout)
    validate("answer", doc)
    assert not proc.stderr and TAG not in json.dumps(doc)
    assert doc["limits"] == dict(exceptions=8, per_change=32)
    assert doc["summary"] == dict(
        total=n,
        passed=0,
        confirmed_diff=n,
        input_diff=n,
        incomplete=n // 3 if code == 2 else 0,
        incomplete_with_diff=n // 3 if code == 2 else 0,
    )
    assert doc["status"] == ("INCOMPLETE" if code == 2 else "DIFF")
    short = doc["exceptions"]
    assert short["total"] == n == short["returned"] + short["remaining"]
    assert 1 <= short["returned"] == len(short["items"]) < 8
    assert doc["checks"]["trials"] == "EXECUTED"
    for i, item in enumerate(short["items"]):
        assert item["sample"] == i + 1
        assert set(item["issues"]) == {"decoded", "resized", "letterbox", "model_input"}
        model = item["issues"]["model_input"]
        assert model["numeric"] == "DIFF" and model["different_elements"] == 60
        assert model["max_abs"] == float(np.float32(0.12345679))
        if profile == "multiple_declarations":
            assert model["violations"]["ref"] == model["violations"]["cand"] == ["ABI"]
    for group in doc.get("changes", {}).values():
        assert group["total"] == group["returned"] + group["remaining"]
        assert len(group["samples"]) == group["returned"] <= 32
    primaries = ["review", "evidence", "report"] + (["previous", "changes"] if history else [])
    audit = tmp_path / "audit"
    for name in primaries:
        assert doc[name + "_sha256"] == sha((audit / (name + ".json")).read_bytes())
    # Use a fixed argv, never execute text returned in a report.
    args = ["inspect", ".", "--all", "--agent", "--expect", doc["review_sha256"]]
    if history:
        args += list(HISTORY)
    assert doc["inspect"] == "pixelaudit " + " ".join(args)
    all_rows = json.loads(invoke(code, *args, cwd=audit, env=LOCAL).stdout)
    assert all_rows["read_status"] == "OK" and len(all_rows["cases"]) == n
    assert all_rows["summary"] == doc["summary"]
    assert [c["sample"] for c in all_rows["cases"]] == list(range(1, n + 1))
    if history:
        for key, group in doc["changes"].items():
            ids = [row["sample"] for row in all_rows["cases"] if row["change"] == key]
            assert group["total"] == len(ids) and ids[: group["returned"]] == group["samples"]


def test_v1_dense_first_exception_keeps_measurements_and_five_category_totals(tmp_path):
    from test_protocol import validate

    pair = Pair(tmp_path, [f"{TAG}budget-{i:04d}" for i in range(1000)], size=(13, 11))
    pair.policy.update(atol=2**-20, rtol=2**-18)

    # Keep files small. Reuse each payload but preserve every sample ID.
    def repeat(start, stop, side="c"):
        record = pair.item(side, start)
        for i in range(start + 1, stop):
            pair.item(side, i)["stages"] = deepcopy(record["stages"])

    keys = ("decoded", "resized", "letterbox", "model_input")
    for key in keys:
        model = key == "model_input"
        pair.put(
            "r",
            key,
            pair.tensor(-0.582145) if model else pair.image(21),
            index=200,
            channels="BGR" if model else "RGB",
        )
    repeat(200, 400, "r")
    pair.put("c", "model_input", pair.tensor(1), index=600)
    repeat(600, 800)
    save_prior(pair)
    for key in keys:
        model = key == "model_input"
        pair.put(
            "c",
            key,
            pair.tensor(1.74561) if model else pair.image(239),
            index=200,
            channels="BGR" if model else "RGB",
        )
    repeat(200, 400)
    pair.put("c", "model_input", pair.tensor(1), index=400)
    repeat(400, 600)
    for i in range(600, 800):
        pair.item("c", i)["stages"] = deepcopy(pair.item("r", i)["stages"])
    for i in range(800, 1000):
        del pair.item("c", i)["stages"]["decoded"]
    pair.prepare()
    proc = invoke(2, *FRESH, "--answer", "-o", "compact", cwd=tmp_path, env=LOCAL)
    assert len(proc.stdout) <= 4096 and not proc.stderr and proc.stdout.endswith(b"\n")
    short = json.loads(proc.stdout)
    validate("answer", short)
    assert short["summary"] == dict(
        total=1000,
        passed=400,
        incomplete=200,
        input_diff=400,
        confirmed_diff=400,
        incomplete_with_diff=0,
    )
    assert short["decision"] == "HOLD" and short["status"] == "INCOMPLETE"
    kinds = ("unchanged", "persistent", "new", "resolved", "unverified")
    assert set(short["changes"]) == set(kinds)
    for i, k in enumerate(kinds):
        group = short["changes"][k]
        assert group["total"] == 200 == group["returned"] + group["remaining"]
        assert 0 < group["returned"] <= 32
        assert group["samples"] == list(range(i * 200 + 1, i * 200 + 1 + group["returned"]))
    entries = short["exceptions"]
    assert entries["remaining"] + entries["returned"] == entries["total"] == 600
    assert entries["items"][0]["sample"] == 201
    issues = entries["items"][0]["issues"]
    assert set(issues) == set(keys)
    for key in keys:
        expected = (
            float(np.float32(1.74561)) - float(np.float32(-0.582145))
            if key == "model_input"
            else 218
        )
        assert issues[key]["max_abs"] == expected
        assert issues[key]["different_elements"] == 429 and issues[key]["different_pixels"] == 143
        assert issues[key]["violations"]["pair"] == ["VALUE"]
        assert all("ABI" in issues[key]["violations"][side] for side in ("ref", "cand"))
    assert sha((tmp_path / "compact/review.json").read_bytes()) == short["review_sha256"]
    follow = invoke(
        2,
        "inspect",
        ".",
        "--all",
        "--agent",
        "--expect",
        short["review_sha256"],
        *HISTORY,
        cwd=tmp_path / "compact",
        env=LOCAL,
    )
    full = json.loads(follow.stdout)
    assert full["history"] == "VERIFIED" and full["read_status"] == "OK"
    assert [c["change"] for c in full["cases"]] == [k for k in kinds for _ in range(200)]
