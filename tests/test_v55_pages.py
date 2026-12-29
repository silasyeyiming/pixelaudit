"""Q6: focus pages advance by report ordinals, not physical manifest positions."""

import json

import numpy as np
import pytest
from test_live import LOCAL
from test_protocol import Pair, invoke, load, validate, write
from v55_contract import FILES, FRESH, HISTORY, SECRET, answer, sample, save_prior


def follow(root, rc, argv, key, value, digest, history):
    # Only run the trusted binary on validated, fixed relative members.
    assert argv == [
        "pixelaudit",
        "inspect",
        ".",
        "--answer=2",
        key,
        str(value),
        "--expect",
        digest,
        *(["--previous", "previous.json"] if history else []),
    ]
    p = invoke(rc, *argv[1:], cwd=root / "audit", env=LOCAL)
    assert p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1
    if key == "--after":
        assert len(p.stdout) <= 8192
    for private in (SECRET, str(root), "data/", ".npy"):
        assert private.encode() not in p.stdout + p.stderr
    result = json.loads(p.stdout)
    validate("answer-v2", result)
    assert result["read_status"] == "OK" and result["exit_code"] == rc
    assert result["expectation"] == "MATCH"
    return result


def walk(root, rc, first, expected, *history):
    opts = ("--expect", first["review_sha256"], *history)
    all_rows = answer(root, rc, "inspect", "audit", "--all", *opts)
    assert all_rows["summary"] == first["summary"]
    rows = all_rows["focus"]["items"]
    assert [r["sample"] for r in rows] == list(range(1, first["summary"]["total"] + 1))
    seen = []
    page = first
    while True:
        assert page["summary"] == first["summary"]
        assert page.get("changes") == first.get("changes")
        for key in ("evidence_sha256", "report_sha256", "review_sha256"):
            assert page[key] == first[key]
        focus = page["focus"]
        batch = focus["items"]
        assert focus["before"] == len(seen)
        assert len(batch) == focus["returned"] <= 8
        assert focus["total"] == len(expected)
        assert batch or not expected
        for row in batch:
            assert row == rows[row["sample"] - 1]
            seen.append(row["sample"])
        assert seen == expected[: len(seen)]
        assert focus["remaining"] == len(expected) - len(seen)
        if not focus["remaining"]:
            assert focus["next_after"] is None
            break
        assert focus["next_after"] == seen[-1]
        page = follow(
            root, rc, focus["next_argv"], "--after", seen[-1], first["review_sha256"], bool(history)
        )
    assert seen == expected
    return rows


@pytest.mark.parametrize("count", [0, 1, 8, 9, 96])
def test_focus_boundaries_and_sparse_high_ordinals(tmp_path, count):
    p = Pair(tmp_path, [SECRET + f"{i:03}" for i in range(1, count + 1)])
    start = 41 if count == 96 else 1
    for i in range(start, count + 1):
        a = p.tensor()
        a[0, i % 3, 0, 0] = i / 128
        p.put("c", "model_input", a, index=i - 1)
    if count == 96:
        p.item("c", 95)["stages"]["model_input"]["channels"] = "BGR"
        p.runs["c"]["cases"].reverse()
        p.runs["r"]["cases"].insert(0, p.runs["r"]["cases"].pop(7))
    p.prepare()
    if not count:
        answer(tmp_path, 2, "compare", *FILES, error=True)
        assert not (tmp_path / "audit").exists()
        return
    doc = answer(tmp_path, 1, "compare", *FILES)
    expected = list(range(start, count + 1))
    assert [x["sample"] for x in doc["focus"]["items"]] == expected[:8]
    rows = walk(tmp_path, 1, doc, expected)
    if count == 96:
        last = sample(tmp_path, 1, 96, "--expect", doc["review_sha256"])
        assert last == rows[95]
        assert last["current"]["model_input"]["max_abs"] == 96 / 128
        assert any(d["side"] == "cand" and d["current"] == "BGR" for d in last["contracts"])
        evidence = load(tmp_path / "audit/evidence.json")
        assert evidence["cases"][95]["cand"] == 0


def test_sparse_recoveries_have_stable_ids_and_pinned_continuations(tmp_path):
    p = Pair(tmp_path, [f"case-{i:03}" for i in range(1, 97)])
    fixed = [3, 8, 11, 29, 36, 51, 56, 89, 96]
    new = [1, 42, 80]
    for i in fixed:
        p.item("c", i - 1)["stages"]["model_input"]["channels"] = "BGR"
    save_prior(p)
    for i in fixed:
        p.item("c", i - 1)["stages"]["model_input"]["channels"] = "RGB"
    for i in new:
        p.put("c", "model_input", p.tensor(0.75), index=i - 1)
    p.runs["c"]["cases"].reverse()
    p.prepare()
    result = answer(tmp_path, 1, *FRESH)
    assert result["summary"]["confirmed_diff"] == len(new)
    rows = walk(tmp_path, 1, result, sorted(fixed + new), *HISTORY)
    assert [r["sample"] for r in rows if r["change"] == "resolved"] == fixed
    assert [r["sample"] for r in rows if r["change"] == "new"] == new
    pin = ("--expect", result["review_sha256"])
    after = ("--after", result["focus"]["next_after"])
    for missing in (pin, HISTORY, ()):
        answer(tmp_path, 2, "inspect", "audit", *after, *missing, error=True)
    for invalid in [0, 2, 96, 97, -1, "1.0", 2**64]:
        answer(tmp_path, 2, "inspect", "audit", "--after", invalid, *pin, *HISTORY, error=True)
    for conflict in [("--all",), ("--sample", "1")]:
        answer(tmp_path, 2, "inspect", "audit", *after, *pin, *HISTORY, *conflict, error=True)
    p.runs["c"]["run_id"] = "other"
    p.prepare()
    other = answer(tmp_path, 1, *FRESH, output="other")
    assert result["review_sha256"] != other["review_sha256"]
    err = answer(
        tmp_path,
        2,
        "inspect",
        "other",
        *after,
        *pin,
        "--previous",
        "other/previous.json",
        error=True,
    )
    assert "EXPECT_MISMATCH" in err["error"].values()


def test_request_for_a_good_row_cannot_hide_an_invalid_far_row(tmp_path):
    p = Pair(tmp_path, [f"row-{i:02}" for i in range(96)])
    p.prepare()
    first = answer(tmp_path, 0, "compare", *FILES)
    assert first["focus"]["items"] == []
    walk(tmp_path, 0, first, [])
    for invalid in [0, 97, -1]:
        answer(tmp_path, 2, "inspect", "audit", "--sample", invalid, error=True)
    folder = tmp_path / "audit"
    evidence, review = (load(folder / (part + ".json")) for part in ("evidence", "review"))
    evidence["cases"][95]["current"]["model_input"]["nonzero_elements"] = 1
    review["evidence_sha256"] = write(folder / "evidence.json", evidence)
    write(folder / "review.json", review)
    answer(tmp_path, 2, "inspect", "audit", "--sample", 1, error=True)


def test_large_row_must_be_available_in_full_on_demand(tmp_path):
    p = Pair(tmp_path)
    for side in ("r", "c"):
        for stage in ("decoded", "resized", "letterbox"):
            p.put(side, stage, np.zeros((1, 3, 8, 12), "<f4"), layout="NCHW", channels="RGB")
        p.put(side, "model_input", np.zeros((1, 8, 12, 3), "|u1"), layout="NHWC", channels="BGR")
        p.item(side)["geometry"]["resized_wh"] = [12, 8]
    save_prior(p)
    p.prepare()
    doc = answer(tmp_path, 1, *FRESH)
    assert doc["focus"]["total"] == doc["focus"]["returned"] == 1
    full = sample(tmp_path, 1, 1, *HISTORY, "--expect", doc["review_sha256"])
    all_rows = answer(tmp_path, 1, "inspect", "audit", "--all", *HISTORY)
    assert all_rows["focus"]["items"] == [full]
    assert full["change"] == "persistent"
    records = {(d["stage"], d["side"], d["field"]): d for d in full["contracts"]}
    for stage in ("decoded", "resized", "letterbox", "model_input"):
        for side in ("ref", "cand"):
            for field in ("layout", "dtype", "channels"):
                d = records[stage, side, field]
                assert d["previous"] == d["current"] != d["expected"]
    (index,) = doc["focus"]["items"]
    assert index["sample"] == 1
    if index != full:
        assert index["index_only"] is True and set(index["omitted"]) == set(full) - {"sample"}
        selected = follow(
            tmp_path, 1, index["sample_argv"], "--sample", 1, doc["review_sha256"], True
        )
        assert selected["focus"]["items"] == [full]
