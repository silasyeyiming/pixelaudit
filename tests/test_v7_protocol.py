"""Reproduce every summary example from public material. Exercise transport failures."""

import json
import os
import subprocess

import pytest
from jsonschema import Draft202012Validator
from test_protocol import BIN, GOLD, ROOT, invoke, load, sha
from v6_boundaries import FILES, fixture

EXAMPLES = ROOT / "contracts/examples"


@pytest.fixture(scope="module")
def validator():
    schema = load(ROOT / "contracts/summary.schema.json")
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_contracts_are_literal_cli_output(tmp_path, validator):
    archive = tmp_path / "audit"
    first = invoke(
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
        "--summary",
        "-o",
        archive,
    )
    d = json.loads(first.stdout)
    detail = invoke(0, *d["sample_argv"][1:], cwd=archive)
    error = invoke(2, "inspect", archive, "--summary", "--expect", "0" * 64)
    for name, packet in [("summary", first), ("summary-detail", detail), ("summary-error", error)]:
        raw = packet.stdout
        assert raw == (EXAMPLES / f"{name}.json").read_bytes()
        assert raw.endswith(b"\n") and raw.count(b"\n") == 1 and len(raw) <= 8192
        assert not packet.stderr and str(tmp_path).encode() not in raw
        data = json.loads(raw)
        validator.validate(data)
        for member, link in data.get("references", {}).items():
            assert sha((archive / member).read_bytes()) == link["sha256"]
    assert d["decision"] == "SYNTHETIC_ONLY" and d["group_count"] == 1
    assert d["groups"][0]["change"] == "resolved"
    row = json.loads(detail.stdout)["detail"]
    observations = row["previous"]["stages"]["model_input"]
    assert observations["over_tolerance_pixels"] == 640
    assert observations["over_tolerance_elements"] == 1920
    assert observations["first_over_xyc"] == [0, 499, 0]
    assert observations["max_at_xyc"] == [320, 499, 0]
    assert row["current"]["stages"]["model_input"]["relation"] == "EQUAL"
    assert json.loads(error.stdout)["error"]["code"] == "EXPECT_MISMATCH"


@pytest.mark.parametrize(
    "packet,path,value",
    [
        ("summary", "format", "pixelaudit.answer/3"),
        ("summary", "status", "DIFF"),
        ("summary", "checks.model_effect", "VERIFIED"),
        ("summary", "checks.history", "NONE"),
        ("summary", "references.report.json.sha256", "bad"),
        ("summary", "groups.0.count", 0),
        ("summary", "groups.0.members.0.0", 0),
        ("summary", "groups.0.stages.model_input.over_tolerance_pixels", -1),
        ("summary-detail", "detail.sample", 0),
        ("summary-detail", "detail.previous.stages.model_input.max_at_xyc", [0, 0, -1]),
        ("summary-detail", "detail.previous.stages.model_input.path", "visible"),
        ("summary-detail", "expectation", "NOT_PROVIDED"),
        ("summary-detail", "references.evidence.json.selector", "REPORT_ID"),
        ("summary-error", "read_status", "OK"),
        ("summary-error", "exit_code", 0),
    ],
)
def test_reject_malformed(packet, path, value, validator):
    data = load(EXAMPLES / f"{packet}.json")
    cur = data
    *prefix, key = path.replace(".json.", "@json.").split(".")
    for k in prefix:
        cur = cur[int(k)] if isinstance(cur, list) else cur[k.replace("@json", ".json")]
    cur[int(key) if isinstance(cur, list) else key] = value
    assert not validator.is_valid(data)


@pytest.mark.parametrize(
    "flags",
    [
        ("inspect", "p", "--cursor", "private-edge"),
        ("inspect", "--cursor=private-edge", "p"),
        ("privately-unknown", "--summary", "private-edge"),
        ("compare", "--summary", "--unknown-option=private-edge"),
        ("pair", "--summary", "--agent", "private-edge"),
        ("recheck", "--summary", "--json", "private-edge"),
    ],
)
def test_early_error_no_echo(tmp_path, flags, validator):
    result = invoke(2, *flags, cwd=tmp_path)
    assert not result.stderr and b"private" not in result.stdout
    data = json.loads(result.stdout)
    assert data["operation_status"] == "ERROR" and data["decision"] == "HOLD"
    validator.validate(data)
    assert list(tmp_path.iterdir()) == []


def test_closed_pipe_is_operation_failure_even_for_pass(tmp_path):
    fixture(tmp_path, ["N1_pass"])
    r, w = os.pipe()
    os.close(r)
    with os.fdopen(w, "wb") as sink:
        ret = subprocess.run(
            [BIN, "compare", *FILES, "--summary", "-o", "audit"],
            cwd=tmp_path,
            stdout=sink,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
    assert ret.returncode == 2 and ret.stderr.strip() == b"pixelaudit: OUTPUT_WRITE"
    archive = tmp_path / "audit"
    assert load(archive / "report.json")["status"] == "PASS"
    pin = sha((archive / "review.json").read_bytes())
    restored = invoke(0, "inspect", archive, "--expect", pin, "--summary")
    assert json.loads(restored.stdout)["read_status"] == "OK"
