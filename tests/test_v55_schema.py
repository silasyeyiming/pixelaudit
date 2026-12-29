"""Synthetic, shareable examples must follow both the schema and the actual CLI."""

import json

import jsonschema
import pytest
from test_protocol import GOLD, ROOT, invoke, load, sha

EX = ROOT / "contracts/examples"


def validator(name):
    schema = load(ROOT / f"contracts/{name}.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def test_published_contracts_from_golden(tmp_path):
    archive = tmp_path / "out"
    ok = invoke(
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
        "--answer=2",
        "-o",
        archive,
    )
    wrong = invoke(2, "inspect", archive, "--answer=2", "--expect", "0" * 64)
    # These files are reproducible illustrations. The scalar checks below are independent.
    assert (EX / "answer-v2.json").read_bytes() == ok.stdout
    assert (EX / "answer-v2-error.json").read_bytes() == wrong.stdout
    assert (EX / "evidence-v2.json").read_bytes() == (archive / "evidence.json").read_bytes()
    answer, error = map(json.loads, (ok.stdout, wrong.stdout))
    answer_schema = validator("answer-v2")
    answer_schema.validate(answer)
    answer_schema.validate(error)
    validator("evidence-v2").validate(load(EX / "evidence-v2.json"))
    assert answer["evidence_sha256"] == sha((EX / "evidence-v2.json").read_bytes())
    assert answer["decision"] == "SYNTHETIC_ONLY"
    assert answer["changes"]["resolved"] == 1
    (row,) = answer["focus"]["items"]
    assert row["previous"]["first_diff"] == "resized"
    assert row["previous"]["model_input"]["nonzero_elements"] == 640 * 3
    assert row["previous"]["model_input"]["first_over_xyc"] == [0, 499, 0]
    assert row["previous"]["geometry"]["cand"]["resized_wh"] == [640, 359]
    assert row["previous"]["geometry"]["ref"]["resized_wh"] == [640, 360]
    assert error["error"]["code"] == "EXPECT_MISMATCH"


@pytest.mark.parametrize(
    ("name", "path", "value"),
    [
        ("answer-v2", "format", "pixelaudit.answer/1"),
        ("answer-v2", "focus.items.0.previous.model_input.max_at_xyc", [0, -1, 0]),
        ("answer-v2", "focus.items.0.current.model_input.nonzero_elements", False),
        ("answer-v2", "focus.items.0.contracts.0.private_path", "private"),
        ("answer-v2", "focus.items.0.sample", 0),
        ("answer-v2", "evidence_sha256", "X" * 64),
        ("answer-v2-error", "read_status", "OK"),
        ("answer-v2-error", "exit_code", 0),
        ("answer-v2-error", "report_sha256", "b" * 64),
        ("evidence-v2", "cases.0.ref", -1),
        ("evidence-v2", "cases.0.current.decoded.cand.secret", 0),
        ("evidence-v2", "cases.0.prior.model_input.nonzero_elements", -1),
        ("evidence-v2", "build_verified", True),
    ],
)
def test_no_undocumented_or_mistyped_fields(name, path, value):
    data = target = load(EX / f"{name}.json")
    *parts, leaf = path.split(".")
    for part in parts:
        target = target[int(part) if isinstance(target, list) else part]
    target[leaf] = value
    assert not validator(name.removesuffix("-error")).is_valid(data)
