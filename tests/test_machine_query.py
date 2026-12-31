"""Versioned, redacted queries use the same measured facts as the archive."""

import json
from test_protocol import GOLD, ROOT, invoke, load, validate, Pair
import pytest


def query(code, *args, **kw):
    r = invoke(code, *args, "--json=2", **kw)
    assert not r.stderr and len(r.stdout.splitlines()) == 1
    d = json.loads(r.stdout)
    assert d["format"] == "pixelaudit.json/2" and d["exit_code"] == code
    assert d["redacted"] is True and b"PrivateCanary" not in r.stdout
    validate("json-v2", d)
    return d


def test_machine_route_and_legacy(tmp_path):
    ref, cand = [ROOT / "examples/start" / (s + ".npy") for s in ("ref", "cand")]
    d = query(1, "diff", ref, cand)
    assert d["numeric"]["over_tolerance_pixels"] == 1
    assert (
        json.loads(invoke(1, "diff", ref, cand, "--json").stdout)["format"] == "pixelaudit.diff/1"
    )
    assert query(2, "diff", "PrivateCanary", cand)["operation_status"] == "ERROR"
    p = query(0, "preflight", "diff", ref, cand)
    assert p["formal_verdict"] is False and p["programs_executed"] is False
    for flags in [["--agent"], ["--answer=3"], ["--json"], ["--json=2"]]:
        err = query(2, "diff", ref, cand, *flags)
        assert err["status"] == "ERROR"


def test_project_and_read(tmp_path):
    p = Pair(tmp_path, ids=("PrivateCanary", "b", "c"))
    p.put("c", "model_input", p.tensor(2), index=0)
    p.item("r", 1)["stages"].pop("model_input")
    p.prepare()
    args = ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]
    out = tmp_path / "results"
    d = query(2, "compare", *args, "-o", out, cwd=tmp_path)
    assert d["status"] == "INCOMPLETE" and d["group_count"] >= 2
    assert d["policy"]["schema"] == 1 and d["policy"]["model_input"]["value_range"] == [0, 1]
    assert d["policy_sha256"] == load(out / "report.json")["policy_sha256"]
    assert d["sample_argv"][3] == "--json=2" and d["sample_argv"][7] == d["review_sha256"]
    pin = ["--expect", d["review_sha256"]]
    full = query(2, "inspect", out, "--all", *pin)
    assert full["read_status"] == "OK" and full["checks"]["archive"] == "VERIFIED"
    assert full["focus"]["items"][1]["gaps"]
    focus = query(2, "inspect", out, "--sample", "1", *pin)
    assert focus["focus"]["items"] == full["focus"]["items"][:1]
    stage = focus["focus"]["items"][0]["current"]["stages"]["model_input"]
    assert stage["numeric"]["max_abs"] == 2 and stage["rules"]["cand"]["range"] == "CONFLICT"
    assert query(2, "inspect", out, "--sample", "1")["read_status"] == "ERROR"
    assert query(2, "inspect", out, "--sample", "1", "--expect", "a" * 64)["read_status"] == "ERROR"
    assert query(2, "inspect", out, "--cursor", "invalid", *pin)["read_status"] == "ERROR"
    assert query(2, "inspect", out, "--after", "3", *pin)["read_status"] == "ERROR"
    (out / "report.json").write_bytes(b"{}")
    assert query(2, "inspect", out, *pin)["read_status"] == "ERROR"


def test_machine_recheck(tmp_path):
    args = [
        "--suite",
        GOLD / "suite.json",
        "--policy",
        GOLD / "full.json",
        "--ref",
        GOLD / "A",
        "--cand",
        GOLD / "C",
    ]
    d = query(0, "recheck", "--previous-run", GOLD / "B", *args, "-o", tmp_path / "after")
    assert d["status"] == "PASS" and d["changes"]["resolved"] == 1
    s = query(
        0,
        "inspect",
        tmp_path / "after",
        "--previous",
        tmp_path / "after/previous.json",
        "--expect",
        d["review_sha256"],
        "--sample",
        "1",
    )
    assert s["checks"]["history"] == "RECOMPUTED"
    assert "previous" in s["focus"]["items"][0]


@pytest.mark.parametrize("command", ["ci", "diff", "compare", "inspect", "recheck", "preflight"])
def test_failure_envelope(command):
    r = query(2, command, "--PrivateCanary")
    assert r["command"] == command and r["operation_status"] == "ERROR"


def test_extended_policy_one_semantics(tmp_path):
    from test_policy_inputs import config

    p = Pair(tmp_path)
    config(p, layout="NHWC")
    for k, x in [("r", -2.0), ("c", -1.85)]:
        p.put(k, "model_input", p.tensor(x).transpose(0, 2, 3, 1).copy(), layout="NHWC")
    p.prepare()
    args = ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]
    pre = query(0, "preflight", "compare", *args, cwd=tmp_path)
    assert pre["detail"]["model_input"] == p.policy["model_input"]
    d = query(0, "compare", *args, "-o", "current", cwd=tmp_path)
    doc = query(
        0, "inspect", "current", "--sample", "1", "--expect", d["review_sha256"], cwd=tmp_path
    )
    stage = doc["focus"]["items"][0]["current"]["stages"]["model_input"]
    assert d["policy"]["model_input"] == p.policy["model_input"]
    assert stage["rules"]["expected"]["layout"] == "NHWC"
    assert stage["rules"]["expected"]["value_range"] == [-3, 3]
    assert stage["numeric"]["relation"] == "WITHIN_TOLERANCE"
    assert all(stage["rules"][k]["status"] == "COMPLIANT" for k in ["ref", "cand"])
    for mode in ["--answer", "--answer=2", "--answer=3", "--json", "--agent", "--summary"]:
        err = invoke(2, "compare", *args, mode, "-o", "untouched", cwd=tmp_path)
        assert b"--json=2" in err.stdout + err.stderr
        assert not (tmp_path / "untouched").exists()
    for mode in ["--answer=2", "--answer=3", "--agent", "--summary"]:
        err = invoke(2, "inspect", "current", mode, cwd=tmp_path)
        assert b"--json=2" in err.stdout + err.stderr
    err = invoke(2, "preflight", "compare", *args, "--answer=3", cwd=tmp_path)
    assert b"--json=2" in err.stdout + err.stderr


def test_bound_pages_preserve_exceptions(tmp_path):
    from v6_boundaries import FILES, fixture
    from test_v7_summary import expand

    fixture(
        tmp_path, ["R6", "R1", "R5", "R3", "H3_coordinates", "H2_codes", "N2_overlap", "N7_tie"]
    )
    first = query(2, "recheck", "--previous-run", "prior", *FILES, "-o", "result", cwd=tmp_path)
    pin = ["--expect", first["review_sha256"]]
    read = ["inspect", "result", "--previous", "result/previous.json"]
    cursor = first["page"]["next_cursor"]
    assert cursor and first["page"]["next_argv"][3] == "--json=2"
    assert first["groups"][0]["representative"] == 7
    page = query(2, *read, *pin, "--cursor", cursor, cwd=tmp_path)
    assert page["page"]["before"] == len(first["groups"]) and not page["page"]["remaining"]
    assert sorted(n for g in first["groups"] + page["groups"] for n in expand(g)) == list(
        range(1, 9)
    )
    for prefix, token in [
        ([], cursor),
        (pin, cursor + "PrivateCanary"),
        (["--expect", "5" * 64], cursor),
    ]:
        assert (
            query(2, *read, *prefix, "--cursor", token, cwd=tmp_path)["operation_status"] == "ERROR"
        )
    assert (
        query(2, "inspect", "result", *pin, "--cursor", cursor, cwd=tmp_path)["operation_status"]
        == "ERROR"
    )


def test_machine_layout_trial_does_not_replace_abi(tmp_path):
    from test_policy_layout import cross

    p, paths = cross(tmp_path)
    p.prepare()
    d = query(
        1,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "out",
        cwd=tmp_path,
    )
    sample = query(
        1, "inspect", "out", "--expect", d["review_sha256"], "--sample", "1", cwd=tmp_path
    )
    trial = sample["focus"]["items"][0]["current"]["layout_trial"]
    assert trial["diagnostic_only"] and trial["status"] == "EXACT"
    assert sample["decision"] == "HOLD" and sample["brief_status"] == "NOT_PROVIDED"
    q = query(
        1,
        "diff",
        *paths,
        "--ref-layout",
        "nhwc",
        "--cand-layout",
        "nchw",
        "--rtol",
        "0.1",
        cwd=tmp_path,
    )
    assert q["layout_trial"] == trial and q["status"] == "DIFF"


def test_ci_v2_binds_the_actual_program(tmp_path):
    from test_live import prepare, producer, ENV, LOCAL, REV
    from test_protocol import sha

    images = prepare(tmp_path)
    exe = producer(tmp_path, "PrivateCanary")
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--program",
        exe,
        "-o",
        "ref",
        cwd=tmp_path,
        env=LOCAL,
    )
    pin = sha(exe.read_bytes())
    d = query(
        0,
        "ci",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--policy",
        "spec/full.json",
        "--ref",
        "ref",
        "--program",
        exe,
        "--program-sha256",
        pin,
        "--revision",
        REV,
        "--job-id",
        "219.2.v2",
        "-o",
        "current",
        cwd=tmp_path,
        env=ENV,
    )
    assert d["checks"]["build"] == "LIVE_VERIFIED" and d["program_sha256"] == pin
    for key in ["build", "report"]:
        assert d[key + "_sha256"] == sha((tmp_path / "current" / (key + ".json")).read_bytes())


def test_pair_v2_uses_only_the_verified_aggregate(tmp_path):
    from test_live import prepare, producer

    images = prepare(tmp_path)
    exe = producer(tmp_path, "PrivateCanary")
    d = query(
        0,
        "pair",
        "--images",
        images,
        "--width",
        "5",
        "--height",
        "4",
        "--ref-program",
        exe,
        "--cand-program",
        exe,
        "--full",
        "-o",
        "live",
        cwd=tmp_path,
    )
    assert d["command"] == "pair" and d["checks"]["current"] == "LIVE_PAIR"
    assert d["sample_argv"][2:4] == ["report", "--json=2"]
    row = query(
        0, "inspect", "live/report", "--sample", "1", "--expect", d["review_sha256"], cwd=tmp_path
    )
    assert row["focus"]["items"][0]["current"]["status"] == "PASS"
    assert not (tmp_path / "live/report/index.html").exists()


def test_query_examples_and_negative_contracts():
    from copy import deepcopy
    from jsonschema import ValidationError

    for suffix in ["", "-detail", "-error"]:
        data = load(ROOT / ("contracts/examples/json-v2" + suffix + ".json"))
        validate("json-v2", data)
        for key, value in [
            ("redacted", False),
            ("format", "pixelaudit.answer/3"),
            ("exit_code", 1),
            ("status", "not known"),
        ]:
            bad = deepcopy(data)
            bad[key] = value
            with pytest.raises(ValidationError):
                validate("json-v2", bad)


@pytest.mark.parametrize(
    "args",
    [
        [b"\xfePrivateCanary", b"--json=2"],
        ["--lang", "--json=2", "inspect", "PrivateCanary"],
        ["--lang=bad", "inspect", "PrivateCanary", "--json=2"],
        ["--json=2", "PrivateCanary"],
    ],
)
def test_malformed_verb_never_echoes_user_data(args):
    import subprocess
    from test_protocol import BIN

    res = subprocess.run([BIN, *args], capture_output=True, timeout=10)
    assert res.returncode == 2 and not res.stderr and b"PrivateCanary" not in res.stdout
    d = json.loads(res.stdout)
    assert d["operation_status"] == "ERROR"
    validate("json-v2", d)
