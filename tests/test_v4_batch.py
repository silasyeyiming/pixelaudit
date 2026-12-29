"""Mixed formal evidence. The expected counts and changes are derived by hand."""

import copy
import json

import pytest
from test_protocol import Pair, validate

from integration.public.assertions import (
    SECRET,
    agent,
    batch_args,
    counts,
    full_result,
    invoke,
    parse,
    sha,
    views,
)


def batch(root, n=1):
    p = Pair(root, [f"{SECRET}-{i}" for i in range(n)])
    p.suite["suite_id"] = p.policy["policy_id"] = SECRET
    for side, run in p.runs.items():
        run["run_id"] = f"{SECRET}-{side}"
        run["producer"].update(
            name=f"{SECRET}-{side}",
            version=SECRET,
            model_family=SECRET,
            platform=SECRET,
            settings=[f"pad={SECRET}"],
        )
    return p


def compare(p, status, expected, *, name="out", opts=(), **checks):
    p.prepare()
    out = p.root / name
    brief = agent(p.root, "compare", status, *batch_args(p.root), "-o", out, *opts)
    assert brief["scope"] == "captured"
    return brief, full_result(out, brief, expected, **checks)


def test_tolerated_maximum_first_failure_and_peak_are_different_locations(tmp_path):
    p = batch(tmp_path)
    p.policy.update(atol=0, rtol=0.5)
    a, b = p.tensor(), p.tensor()
    # Largest absolute error is exactly on the relative tolerance boundary.
    a[0, 0, 0, 0], b[0, 0, 0, 0] = 1, 0.5
    b[0, 1, 0, 3], b[0, 2, 3, 4] = 0.125, 0.25
    ref, cand = p.put("r", "model_input", a), p.put("c", "model_input", b)
    quick = agent(tmp_path, "diff", "DIFF", ref, cand, "--atol", "0", "--rtol", "0.5")
    assert quick["metrics"]["max_abs"] == 0.5
    assert quick["metrics"]["max_at_xyc"] == [0, 0, 0]
    assert quick["metrics"]["different_pixels"] == 2
    assert quick["first_at_xyc"] == [3, 0, 1]
    assert quick["focus"] == {
        "first_at_xyc": [3, 0, 1],
        "region_count": 2,
        "peak_region": {
            "bbox_xyxy": [4, 3, 5, 4],
            "different_pixels": 1,
            "different_elements": 1,
            "max_abs": 0.25,
            "max_at_xyc": [4, 3, 2],
        },
    }
    brief, _ = compare(p, "DIFF", counts(1, 0, 0, 1, 1), opts=("--no-html",), html=False)
    (case,) = brief["cases"]
    assert case["focus"] == {"model_input": quick["focus"]}
    assert case["stages"]["model_input"]["metrics"] == quick["metrics"]


def test_truncated_mixed_overlap_and_hidden_payload(tmp_path):
    p = batch(tmp_path, 8)
    # Four purely changed cases, wrong source, missing input, changed + missing, pass.
    for i in (0, 1, 2, 3, 4, 6):
        a = p.tensor()
        a[0, 2, 2, 4] = 0.75
        p.put("c", "model_input", a, i)
    p.item(index=4)["source_sha256"] = "a" * 64
    p.item(index=5)["stages"]["model_input"]["file"] = f"data/{SECRET}.npy"
    del p.item(index=6)["stages"]["decoded"]
    p.runs["c"]["cases"].reverse()
    expected = counts(8, 1, 3, 5, 5, 1)
    short, raw = compare(p, "INCOMPLETE", expected)
    assert short["omitted_cases"] == 4 and not short["errors"]
    assert {c["status"] for c in short["cases"]} == {"DIFF", "INCOMPLETE"}
    assert any(c["errors"] for c in short["cases"])
    assert any(c["first_diff"] == "model_input" for c in short["cases"])
    assert [c["status"] for c in raw["cases"]] == ["DIFF"] * 4 + ["INCOMPLETE"] * 3 + ["PASS"]
    wrong, missing, both = raw["cases"][4:7]
    assert wrong["errors"] == ["SOURCE_MISMATCH"] and wrong["first_diff"] is None
    assert all(d["metrics"] is None for d in wrong["stages"].values())
    assert missing["errors"] == ["MISSING"] and missing["final_input"] == "INCOMPLETE"
    assert both["errors"] == ["MISSING"] and both["final_input"] == "DIFF"
    assert both["stages"]["model_input"]["metrics"]["max_at_xyc"] == [4, 2, 2]
    (view,) = views(tmp_path / "out/index.html")
    assert "raw_zlib" in view and SECRET in json.dumps(raw)
    # A user can explicitly preview a local record, without changing either
    # the formal verdict or the redacted handoff. Wrong sources stay isolated.
    brief, _ = compare(
        p, "INCOMPLETE", expected, name="local", opts=("--preview", "local"), local=True
    )
    assert brief == short
    (local,) = views(tmp_path / "local/index.html", local=True)
    assert not any(key.startswith(wrong["id"] + "/") for key in local["preview"]["items"])
    assert any("pixels" in item for item in local["preview"]["items"].values())


def test_wrong_source_first_and_last_difference_still_represented(tmp_path):
    p = batch(tmp_path, 6)
    for i in range(5):
        p.item(index=i)["source_sha256"] = "b" * 64
    p.put("c", "model_input", p.tensor(1), 5)
    brief, _ = compare(p, "INCOMPLETE", counts(6, 0, 5, 1, 1))
    cases = brief["cases"]
    assert brief["omitted_cases"] == 3
    assert any(c["sample"] == 6 and c["status"] == "DIFF" for c in cases)
    wrong = next(c for c in cases if c["errors"] == ["SOURCE_MISMATCH"])
    assert wrong["first_diff"] is None
    assert wrong["focus"] == {}
    assert all(stage["metrics"] is None for stage in wrong["stages"].values())


def test_overlap_with_single_sided_input_fact(tmp_path):
    p = batch(tmp_path)
    p.put("r", "model_input", p.tensor(1.25))
    del p.item()["stages"]["model_input"]
    brief, _ = compare(p, "INCOMPLETE", counts(1, 0, 1, 1, 1, 1))
    (case,) = brief["cases"]
    d = case["stages"]["model_input"]
    assert case["focus"] == {}
    assert case["first_diff"] == "model_input" and case["final_input"] == "INCOMPLETE"
    assert case["last_match_before"] == "letterbox"
    assert (d["ref_codes"], d["cand_codes"], d["metrics"]) == (["RANGE"], ["MISSING"], None)


def test_pass_count_does_not_override_batch_error(tmp_path):
    p = batch(tmp_path)
    extra = copy.deepcopy(p.item())
    extra["id"] = f"{SECRET}-extra"
    p.runs["c"]["cases"].append(extra)
    brief, _ = compare(p, "INCOMPLETE", counts(1, 1, 0, 0, 0))
    assert brief["errors"] == ["CASE_SET"] and brief["cases"] == []


def test_input_mode_and_one_sided_optional_stage(tmp_path):
    p = batch(tmp_path)
    del p.item()["stages"]["resized"]
    p.put("c", "model_input", p.tensor(0.5))
    expected = counts(1, 0, 0, 1, 1)
    full, _ = compare(p, "DIFF", expected)
    (case,) = full["cases"]
    assert case["stages"]["resized"]["status"] == "SKIP"
    assert case["stages"]["decoded"]["status"] == "PASS"
    assert case["first_diff"] == "model_input" and case["last_match_before"] == "letterbox"
    p.policy["mode"] = "input"
    limited, _ = compare(p, "DIFF", expected, name="input", opts=("--no-html",), html=False)
    (case,) = limited["cases"]
    assert case["last_match_before"] is None
    assert case["first_diff"] == "model_input"
    assert all(
        case["stages"][key]["status"] == "SKIP" for key in ("decoded", "resized", "letterbox")
    )
    assert limited["skipped"] == dict(decoded=1, resized=1, letterbox=1, model_input=0)


def test_recheck_five_categories_and_independent_legacy_output(tmp_path):
    p = batch(tmp_path, 5)
    # Previous statuses: DIFF DIFF PASS PASS PASS.
    for i in (0, 1):
        p.put("c", "model_input", p.tensor(0.5), i)
    compare(p, "DIFF", counts(5, 3, 0, 2, 2))
    old = tmp_path / "out/report.json"
    frozen = old.read_bytes()
    # New statuses: PASS DIFF DIFF PASS INCOMPLETE.
    p.runs["c"]["run_id"] = f"{SECRET}-fresh"
    p.runs["c"]["producer"]["version"] = "Next" + SECRET
    p.put("c", "model_input", p.tensor(), 0)
    p.put("c", "model_input", p.tensor(0.75), 2)
    del p.item(index=4)["stages"]["model_input"]
    p.prepare()
    args = batch_args(tmp_path, old)
    out = tmp_path / "after"
    brief = agent(tmp_path, "recheck", "INCOMPLETE", *args, "-o", out)
    full_result(out, brief, counts(5, 2, 1, 2, 2))
    assert old.read_bytes() == frozen
    change = parse((out / "changes.json").read_bytes())
    validate("changes", change)
    assert change["previous_sha256"] == sha(frozen)
    assert change["current_sha256"] == brief["report_sha256"]
    names = ["resolved", "persistent", "new", "unchanged", "unverified"]
    assert [x["change"] for x in change["cases"]] == names
    assert brief["changes"] == dict.fromkeys(names, 1)
    assert brief["environment_change_count"] == 1
    legacy = invoke(tmp_path, 2, "recheck", *args, "--json", "-o", "legacy")
    assert legacy.stdout == (out / "report.json").read_bytes()
    for leaf in ("report.json", "analysis.json", "changes.json"):
        assert (out / leaf).read_bytes() == (tmp_path / "legacy" / leaf).read_bytes()


@pytest.mark.parametrize(
    "damage", ["stale", "policy", "reference", "optional", "summary", "forged", "old_engine"]
)
def test_recheck_rejects_history_substitution(tmp_path, damage):
    p = batch(tmp_path)
    short, _ = compare(p, "PASS", counts(1, 1, 0, 0, 0))
    old = tmp_path / "out/report.json"
    if damage != "stale":
        p.runs["c"]["run_id"] = "fresh"
    if damage == "policy":
        p.policy["atol"] = 0.01
    elif damage == "reference":
        p.put("r", "model_input", p.tensor(0.25))
    elif damage == "optional":
        del p.item()["stages"]["resized"]
    elif damage in ("summary", "forged", "old_engine"):
        data = parse(old.read_bytes())
        if damage == "summary":
            data = short
        elif damage == "old_engine":
            data["engine_version"] = "0.1.0-alpha.3"
        else:
            data["exit_code"] = 1
        old = tmp_path / f"{SECRET}.json"
        old.write_text(json.dumps(data))
    p.prepare()
    candidate = tmp_path / "result"
    agent(
        tmp_path,
        "recheck",
        "ERROR",
        *batch_args(tmp_path, old),
        "-o",
        candidate,
        error="BASELINE_CHANGED",
    )
    assert not candidate.exists() and not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize("bad_input", ["suite", "policy", "run", "synthetic", "duplicate"])
def test_malformed_records_are_execution_errors(tmp_path, bad_input):
    p = batch(tmp_path)
    if bad_input == "synthetic":
        p.runs["c"]["producer"]["kind"] = "synthetic"
    p.prepare()
    if bad_input == "duplicate":
        f = tmp_path / "suite.json"
        f.write_text('{"schema":1,' + f.read_text()[1:])
    elif bad_input != "synthetic":
        f = tmp_path / ("c/run.json" if bad_input == "run" else bad_input + ".json")
        f.write_text(f'{{"{SECRET}":"</script><script>"}}')
    out = tmp_path / "new"
    agent(tmp_path, "compare", "ERROR", *batch_args(tmp_path), "-o", out, error="INPUT_READ")
    assert not out.exists()


def test_paths_escape_and_build_guard(tmp_path):
    p = batch(tmp_path)
    p.item()["stages"]["model_input"]["file"] = f"../../{SECRET}.npy"
    _, doc = compare(p, "INCOMPLETE", counts(1, 0, 1, 0, 0))
    assert doc["cases"][0]["errors"] == ["UNSAFE_PATH"]
    args = batch_args(tmp_path)
    never = tmp_path / "r/inside"
    agent(tmp_path, "compare", "ERROR", *args, "-o", never, error="INVALID_ARGUMENT")
    assert not never.exists()
    guarded = tmp_path / "guarded"
    result = agent(
        tmp_path,
        "compare",
        "ERROR",
        *args,
        "-o",
        guarded,
        env={"PIXELAUDIT_REQUIRE_BUILD": "1"},
        error="INPUT_READ",
    )
    assert "ci" in result["next_step"].lower()
    assert not guarded.exists()


@pytest.mark.parametrize("command", ["compare", "recheck"])
def test_mutually_exclusive_json_with_otherwise_valid_inputs(tmp_path, command):
    p = batch(tmp_path)
    previous = None
    if command == "recheck":
        compare(p, "PASS", counts(1, 1, 0, 0, 0))
        previous = tmp_path / "out/report.json"
        p.runs["c"]["run_id"] = f"{SECRET}-fresh"
    p.prepare()
    out = tmp_path / f"{SECRET}-conflict"
    agent(
        tmp_path,
        command,
        "ERROR",
        *batch_args(tmp_path, previous),
        "-o",
        out,
        "--json",
        error="INVALID_ARGUMENT",
    )
    assert not out.exists() and not list(tmp_path.glob(".pixelaudit-*"))
