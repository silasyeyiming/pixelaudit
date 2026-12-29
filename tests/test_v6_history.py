"""A code disappearing does not establish recovery if the check no longer applies."""

import json

import numpy as np
import pytest
from test_live import LOCAL
from test_protocol import Pair, invoke, validate
from v55_contract import FILES, FRESH, HISTORY, SAVED, save_prior

MODEL = "model_input"


def inspect_both(p, before, after, saved, current_code=1):
    before()
    p.prepare()
    invoke(1, "compare", *FILES, "--answer=3", "-o", "old", cwd=p.root, env=LOCAL)
    save_prior(p)
    after()
    p.prepare()
    args = SAVED if saved else FRESH
    direct = invoke(current_code, *args, "--answer=3", "-o", "audit", cwd=p.root, env=LOCAL)
    doc = json.loads(direct.stdout)
    validate("answer-v3", doc)
    again = invoke(
        current_code,
        "inspect",
        "audit",
        *HISTORY,
        "--answer=3",
        "--all",
        "--expect",
        doc["review_sha256"],
        cwd=p.root,
        env=LOCAL,
    )
    check = json.loads(again.stdout)
    assert doc["focus"]["items"] == check["focus"]["items"]
    (row,) = check["focus"]["items"]
    return row


@pytest.mark.parametrize("code", ["RANGE", "NONFINITE"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("saved", [False, True])
def test_no_value_lifecycle_when_one_round_does_not_check_that_type(tmp_path, code, reverse, saved):
    p = Pair(tmp_path)
    bad = p.tensor()
    bad.flat[2] = 1.25 if code == "RANGE" else np.nan

    def invalid():
        p.put("c", MODEL, bad)

    def wrong_type():
        p.put("c", MODEL, p.tensor().astype("|u1"))

    operations = [wrong_type, invalid] if reverse else [invalid, wrong_type]
    row = inspect_both(p, *operations, saved)
    (observation,) = [k for k in row["issues"] if k["code"] == code]
    assert observation["change"] == "UNVERIFIED"
    assert observation["observed_current"] is reverse
    assert observation["observed_previous"] is not reverse
    assert all(k["change"] == "UNVERIFIED" for k in row["issues"] if k["code"] == "VALUE")
    if not reverse:
        assert row["current"]["stages"][MODEL]["rules"]["cand"]["range"] == "NOT_APPLICABLE"


@pytest.mark.parametrize("saved", [False, True])
def test_abi_field_moves_under_same_side_and_code(tmp_path, saved):
    p = Pair(tmp_path)

    def wrong_channel():
        p.put("c", MODEL, p.tensor(), channels="BGR")

    def wrong_layout():
        p.put("c", MODEL, p.tensor().transpose(0, 2, 3, 1), layout="NHWC")

    row = inspect_both(p, wrong_channel, wrong_layout, saved)
    assert row["change"] == "persistent"
    # NCHW [1,3,4,5] to NHWC [1,4,5,3] preserves extents but
    # creates an independently observable physical SHAPE mismatch.
    assert [
        (k["code"], k["side"], k["field"], k["change"]) for k in row["issues"] if k["code"] != "ABI"
    ] == [("SHAPE", "pair", None, "NEW")]
    abi = [k for k in row["issues"] if k["code"] == "ABI"]
    assert all(k["side"] == "cand" for k in abi)
    assert {(k["field"], k["change"]) for k in abi} == (
        {(None, "PERSISTENT")} if saved else {("channels", "NO_LONGER_OBSERVED"), ("layout", "NEW")}
    )


@pytest.mark.parametrize("saved", [False, True])
def test_old_exceedance_is_not_recovered_by_losing_the_array(tmp_path, saved):
    p = Pair(tmp_path)

    def mismatch():
        p.put("c", MODEL, p.tensor(0.5))

    def lost():
        p.item()["stages"].pop(MODEL)

    row = inspect_both(p, mismatch, lost, saved, 2)
    assert row["change"] == "unverified"
    assert [(k["code"], k["change"]) for k in row["issues"]] == [("VALUE", "UNVERIFIED")]
    assert row["gaps"] == [{"stage": MODEL, "side": "cand", "reason": "NOT_DECLARED"}]


@pytest.mark.parametrize("stage", [MODEL, "decoded", "letterbox"])
@pytest.mark.parametrize("wrong", [False, True])
def test_abi_does_not_excuse_impossible_side_shape(tmp_path, stage, wrong):
    """A report cannot assert a SHAPE on a matching NHWC or hide a real mismatch."""
    from test_protocol import load, write

    p = Pair(tmp_path, size=(3, 3))
    w = 2 if wrong else 3
    model = stage == MODEL
    old = np.zeros((1, 3, w, 3), dtype="<f4" if model else "|u1")
    p.put("c", stage, old, layout="NHWC")
    if stage == "letterbox":
        p.item()["geometry"]["resized_wh"] = [w, 3]
        p.put("c", "resized", old[0])
    p.prepare()
    invoke(1, "compare", *FILES, "--answer=3", "-o", "old", cwd=tmp_path, env=LOCAL)
    path = tmp_path / "old/report.json"
    report = load(path)
    d = report["cases"][0]["stages"][stage]
    assert d["cand_codes"] == (["SHAPE", "ABI"] if wrong else ["ABI"])
    save_prior(p)
    p.put("c", stage, p.tensor() if model else p.image())
    if stage == "letterbox":
        p.item()["geometry"]["resized_wh"] = [3, 3]
        p.put("c", "resized", p.image())
    p.prepare()
    good = invoke(0, *SAVED, "--answer=3", "-o", "verified", cwd=tmp_path, env=LOCAL)
    assert json.loads(good.stdout)["changes"]["resolved"] == 1
    # Either layout of [1,3,2,3] is non-square. Both layouts of
    # [1,3,3,3] are square. Alter only the presence of the side code.
    d["cand_codes"] = ["ABI"] if wrong else ["SHAPE", "ABI"]
    if stage == MODEL and not wrong:
        d["codes"] = ["SHAPE", "ABI"]
    # A standalone report has no sibling review hash to catch this.
    write(tmp_path / "standalone.json", report)
    bad = invoke(
        2,
        "recheck",
        "--previous",
        "standalone.json",
        *FILES,
        "--answer=3",
        "-o",
        "bad",
        cwd=tmp_path,
        env=LOCAL,
    )
    assert json.loads(bad.stdout)["status"] == "ERROR"
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize(
    "size,mutation,possible",
    [
        ((4, 3), "drop", False),
        ((3, 2), "drop", False),
        ((3, 3), "drop", True),
        ((3, 2), "max", False),
        ((4, 3), "float-max", True),
    ],
)
def test_legacy_physical_comparability(tmp_path, size, mutation, possible):
    from test_protocol import load, write

    p = Pair(tmp_path, size=size)
    x = p.tensor()
    x[0, 0, 0, 0] = np.finfo(np.float32).max
    p.put("c", MODEL, x, channels="BGR")
    p.prepare()
    invoke(1, "compare", *FILES, "--answer=3", "-o", "old", cwd=tmp_path, env=LOCAL)
    report = load(tmp_path / "old/report.json")
    d = report["cases"][0]["stages"][MODEL]
    assert set(d["cand_codes"]) == {"ABI", "RANGE"}
    if mutation == "drop":
        # A layout mismatch is possible only for the 3x3 control. The
        # declaration might be wrong, but RANGE fixes the dtype to FP32.
        d["metrics"] = None
        d["codes"].remove("VALUE")
    elif mutation == "max":
        peak = float(np.finfo(np.float32).max) * 1.5
        d["metrics"].update(max_abs=peak, mean_abs=peak / x.size)
    write(tmp_path / "prior.json", report)
    save_prior(p)
    p.put("c", MODEL, p.tensor())
    p.prepare()
    resp = invoke(
        0 if possible else 2,
        "recheck",
        "--previous",
        "prior.json",
        *FILES,
        "--answer=3",
        "-o",
        "new",
        cwd=tmp_path,
        env=LOCAL,
    )
    assert json.loads(resp.stdout)["status"] == ("PASS" if possible else "ERROR")


@pytest.mark.parametrize("side", ["current", "prior"])
@pytest.mark.parametrize("field,bad", [("nonzero_elements", 1), ("first_over_xyc", [0, 0, 0])])
def test_finite_range_supplement_and_rebound_archive(tmp_path, side, field, bad):
    from test_protocol import load
    from test_v55_archive import refresh

    p = Pair(tmp_path)
    p.policy.update(atol=0, rtol=0.25)
    a, b = p.tensor(), p.tensor()
    a.flat[:2] = [8.0, 0.25]
    b.flat[:2] = [9.0, 0.375]
    p.put("r", MODEL, a)
    p.put("c", MODEL, b)
    save_prior(p)
    p.prepare()
    live = invoke(1, *FRESH, "--answer=3", "-o", "audit", cwd=tmp_path, env=LOCAL)
    read = invoke(1, "inspect", "audit", *HISTORY, "--answer=3", cwd=tmp_path, env=LOCAL)
    (row,) = json.loads(read.stdout)["focus"]["items"]
    assert [row] == json.loads(live.stdout)["focus"]["items"]
    for key in ("current", "previous"):
        d = row[key]["stages"][MODEL]
        assert "RANGE" in d["ref_codes"] and "RANGE" in d["cand_codes"]
        m = d["numeric"]
        # 1 <= 0.25*8, yet 0.125 > 0.25*0.25 at the following pixel.
        assert m["max_abs"] == 1 and m["max_at_xyc"] == [0, 0, 0]
        assert m["first_over_xyc"] == [1, 0, 0]
        assert m["over_tolerance_pixels"] == m["over_tolerance_elements"] == 1
        assert m["nonzero_elements"] == 2
    archive = tmp_path / "audit"
    evidence = load(archive / "evidence.json")
    evidence["cases"][0][side][MODEL][field] = bad
    refresh(archive, evidence)
    rejected = invoke(2, "inspect", "audit", *HISTORY, "--answer=3", cwd=tmp_path, env=LOCAL)
    assert json.loads(rejected.stdout)["status"] == "ERROR"


def test_missing_geometry_does_not_hide_known_conflicts(tmp_path):
    p = Pair(tmp_path)
    p.item().pop("geometry")
    p.put("c", "letterbox", np.zeros((4, 2, 3), dtype="|u1"), channels="RGB")
    p.prepare()
    direct = invoke(2, "compare", *FILES, "--answer=3", "-o", "audit", cwd=tmp_path, env=LOCAL)
    read = invoke(2, "inspect", "audit", "--answer=3", cwd=tmp_path, env=LOCAL)
    (row,) = json.loads(read.stdout)["focus"]["items"]
    assert [row] == json.loads(direct.stdout)["focus"]["items"]
    d = row["current"]["stages"]["letterbox"]
    rules = d["rules"]["cand"]
    assert d["status"] == "INCOMPLETE" and set(d["cand_codes"]) == {"SHAPE", "MISSING", "ABI"}
    assert rules["geometry"] == "UNKNOWN"
    assert rules["shape"] == rules["channels"] == rules["status"] == "CONFLICT"
    assert row["gaps"] == [{"stage": "letterbox", "side": "cand", "reason": "GEOMETRY_MISSING"}]


def test_same_version_answer_example_is_a_real_recomputed_result(tmp_path):
    from test_protocol import GOLD, ROOT

    p = invoke(
        0,
        "recheck",
        "--previous-run",
        GOLD / "B",
        "--suite",
        GOLD / "suite.json",
        "--policy",
        GOLD / "full.json",
        "--ref",
        GOLD / "A",
        "--cand",
        GOLD / "C",
        "--answer=3",
        "-o",
        tmp_path / "audit",
        env=LOCAL,
    )
    assert p.stdout == (ROOT / "contracts/examples/answer-v3.json").read_bytes()
    doc = json.loads(p.stdout)
    validate("answer-v3", doc)
    assert doc["decision"] == "SYNTHETIC_ONLY"
    (sample,) = doc["focus"]["items"]
    before = sample["previous"]["stages"][MODEL]["numeric"]
    assert before["max_at_xyc"] == [320, 499, 0] and before["over_tolerance_pixels"] == 640
    assert sample["current"]["stages"][MODEL]["numeric"]["relation"] == "EQUAL"


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_pair_shape_stays_when_only_one_side_gains_an_extent_violation(tmp_path, saved, reverse):
    p = Pair(tmp_path)

    def normal_extent():
        p.put("c", MODEL, p.tensor().transpose(0, 2, 3, 1), layout="NHWC")

    def wrong_extent():
        p.put("c", MODEL, np.zeros((1, p.h, p.w + 1, 3), dtype="<f4"), layout="NHWC")

    before, after = (wrong_extent, normal_extent) if reverse else (normal_extent, wrong_extent)
    row = inspect_both(p, before, after, saved)
    assert {(i["side"], i["code"], i["change"]) for i in row["issues"]} == {
        ("cand", "ABI", "PERSISTENT"),
        ("pair", "SHAPE", "PERSISTENT"),
        ("cand", "SHAPE", "NO_LONGER_OBSERVED" if reverse else "NEW"),
    }


@pytest.mark.parametrize("mode", ["same", "missing", "hash", "source", "verified"])
def test_do_not_forge_a_pair_shape_from_declarations(tmp_path, mode):
    p = Pair(tmp_path)
    wide = np.zeros((1, 3, p.h, p.w + 1), dtype="<f4")
    p.put("c", MODEL, wide)
    if mode == "same":
        p.put("r", MODEL, wide)
    elif mode == "missing":
        p.item("r")["stages"].pop(MODEL)
    elif mode == "hash":
        p.item("r")["stages"][MODEL]["sha256"] = "f" * 64
    elif mode == "source":
        p.item("r")["source_sha256"] = "f" * 64
    p.prepare()
    rc = 1 if mode in ("same", "verified") else 2
    result = invoke(rc, "compare", *FILES, "--answer=3", "-o", "audit", cwd=tmp_path, env=LOCAL)
    read = invoke(rc, "inspect", "audit", "--answer=3", cwd=tmp_path, env=LOCAL)
    (row,) = json.loads(result.stdout)["focus"]["items"]
    assert [row] == json.loads(read.stdout)["focus"]["items"]
    observed = {i["side"] for i in row["issues"] if i["code"] == "SHAPE" and i["stage"] == MODEL}
    assert observed == (
        {"cand", "ref"} if mode == "same" else {"cand", "pair"} if mode == "verified" else {"cand"}
    )


@pytest.mark.parametrize("mode", ["derived", "invalid", "real"])
def test_terminal_reports_verified_raster_size_not_a_geometry_guess(tmp_path, mode):
    p = Pair(tmp_path)
    p.put("c", "resized", p.image()[:-1])
    if mode == "derived":
        p.item()["geometry"] = dict(resized_wh=[2, 2], pad_ltrb=[1, 1, 2, 1], evidence="derived")
    elif mode == "real":
        p.item()["geometry"] = dict(resized_wh=[5, 3], pad_ltrb=[0, 0, 0, 1], evidence="observed")
    p.prepare()
    rc = 1 if mode == "real" else 2
    result = invoke(rc, "compare", *FILES, "-o", "audit", cwd=tmp_path, env=LOCAL)
    assert "缩放宽高 [5, 4] → [5, 3]" in result.stderr.decode()
    doc = json.loads(invoke(rc, "inspect", "audit", "--answer=3", cwd=tmp_path, env=LOCAL).stdout)
    geom = doc["focus"]["items"][0]["current"]["geometry"]["cand"]
    assert geom["valid_xyxy_exclusive"] == ([0, 0, 5, 3] if mode == "real" else None)


@pytest.mark.parametrize(
    "failure",
    [
        "none",
        "optional",
        "original",
        "missing",
        "schema",
        "hash",
        "letterbox-hash",
        "letterbox-missing",
        "overlap",
        "disputed",
    ],
)
def test_valid_area_needs_verified_linked_evidence(tmp_path, failure):
    from test_v6_boundaries import unpack_page
    from v6_boundaries import fixture

    p = fixture(tmp_path, ["N1_pass"])
    for side in ("r", "c"):
        height = 5 if failure == "disputed" and side == "c" else 6
        p.item(side)["geometry"].update(resized_wh=[12, height], pad_ltrb=[0, 0, 0, 7 - height])
        p.put(side, "resized", p.image(16)[:height])
    records = p.item()["stages"]
    stage = "letterbox" if failure.startswith("letterbox") else "resized"
    path = tmp_path / "c" / records[stage]["file"]
    if failure == "optional":
        del records["resized"]
    elif failure == "original":
        next((tmp_path / "originals").iterdir()).write_bytes(b"invalid PNG")
    elif failure in ("missing", "letterbox-missing"):
        path.unlink()
    elif failure in ("hash", "letterbox-hash", "disputed"):
        records[stage]["sha256"] = "f" * 64
    elif failure == "schema":
        records[stage]["layout"] = "NCHW"
    elif failure == "overlap":
        p.item().pop("geometry")
        p.put("c", "letterbox", p.image(16)[:4])
    p.prepare()
    ok = failure in ("none", "optional")
    rc = 0 if ok else 2
    args = ("compare", *FILES, "--originals", "originals", "--explain")
    invoke(rc, *args, "-o", "page", cwd=tmp_path, env=LOCAL)
    _, html = unpack_page(tmp_path / "page/index.html")
    direct = invoke(rc, *args, "--answer=3", "-o", "answer", cwd=tmp_path, env=LOCAL)
    again = invoke(rc, "inspect", "page", "--answer=3", "--all", cwd=tmp_path, env=LOCAL)
    (row,) = html["focus"]["items"]
    for d in [json.loads(direct.stdout), json.loads(again.stdout)]:
        assert d["focus"]["items"] == [row]
        trial = d["padding_trials"][0]["current"]
        assert trial["status"] == ("UNCHANGED" if ok else "UNAVAILABLE")
        if not ok:
            assert "regions" not in trial
    current = row["current"]
    g = current["geometry"]
    assert g["relation"] == ("AGREE" if ok else "CONFLICT" if failure == "disputed" else "UNKNOWN")
    assert (
        g["cand"]["valid_xyxy_exclusive"] == ([0, 0, 12, 6] if ok else None)
        if g["cand"]
        else failure == "overlap"
    )
    assert g["ref"]["valid_xyxy_exclusive"] == (None if failure == "original" else [0, 0, 12, 6])
    stage = current["stages"]["letterbox"]
    assert stage["rules"]["cand"]["geometry"] == ("COMPLIANT" if ok else "UNKNOWN")
    if failure in ("hash", "missing", "schema", "disputed"):
        assert stage["numeric"]["relation"] == "EQUAL"
        assert stage["rules"]["cand"]["channels"] == "COMPLIANT"
    if failure == "overlap":
        assert {i["side"] for i in row["issues"] if i["code"] == "SHAPE"} == {"pair", "cand"}


@pytest.mark.parametrize("version", [2, 3])
def test_input_only_does_not_require_canvas_geometry(tmp_path, version):
    p = Pair(tmp_path)
    p.policy["mode"] = "input"
    (tmp_path / "c" / p.item()["stages"]["letterbox"]["file"]).unlink()
    p.prepare()
    flag = f"--answer={version}"
    direct = invoke(2, "compare", *FILES, flag, "-o", "audit", cwd=tmp_path, env=LOCAL)
    again = invoke(2, "inspect", "audit", flag, "--all", cwd=tmp_path, env=LOCAL)
    for packet in (direct, again):
        doc = json.loads(packet.stdout)
        validate(f"answer-v{version}", doc)
        (row,) = doc["focus"]["items"]
        assert row["gaps"] == [{"stage": "letterbox", "side": "cand", "reason": "MISSING"}]
        assert row["current"]["final_input"] == "PASS"


def test_legacy_agent_notes_qualify_a_synthetic_double_error(tmp_path):
    from v6_boundaries import fixture, known_answer

    pair = fixture(tmp_path, ["R2"])
    assert known_answer(pair) == {"ref": 252, "cand": 252}
    direct = invoke(0, "compare", *FILES, "--agent", "-o", "audit", cwd=tmp_path, env=LOCAL)
    check = invoke(0, "inspect", "audit", "--agent", cwd=tmp_path, env=LOCAL)
    for packet, key in ((direct, "scope_note"), (check, "read_note")):
        doc = json.loads(packet.stdout)
        assert doc["scope"] == "synthetic" and doc["status"] == "PASS"
        assert "合成记录仅供演示。同端连续性、跨阶段传播和模型效果均未核。" in doc[key]
