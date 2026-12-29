"""The shortcuts only shorten entry. All trust and historical checks stay live."""

import json
import os

import pytest
from test_protocol import load, sha
from test_v55_guide import before, guide, inventory, mixed_batch, prefill


def form(root):
    args = prefill(root)
    return dict(
        images=str(args[2]),
        ref_program=str(args[4]),
        cand_program=str(args[6]),
        width=5,
        height=4,
        out="new output",
    )


@pytest.mark.parametrize("using_report", [True, False])
def test_gate_and_pin_from_shortcuts(tmp_path, using_report):
    batch = mixed_batch(tmp_path / "含 ' 空格")
    previous = before(tmp_path, batch) if using_report else batch / "previous"
    command = ["recheck", *(["--report"] if using_report else [])]
    snapshot = inventory(tmp_path)
    for answer in ("", "no", "q"):
        result = guide(tmp_path, 0, batch, "report", previous, answer, params=command)
        assert "取消" in result.stderr and inventory(tmp_path) == snapshot
    confirmed = guide(tmp_path, 2, batch, "report", "missing", previous, "y", params=command)
    assert confirmed.stderr.count("重新输入") == 1
    assert ("引用旧报告" if using_report else "重算旧候选") in confirmed.stderr
    assert "恢复 #1" in confirmed.stderr and "新增 #2" in confirmed.stderr
    report = tmp_path / "report"
    pin = sha((report / "review.json").read_bytes())
    assert pin in confirmed.stderr
    read = report.rename(tmp_path / "迁移 只读")
    state = inventory(read)
    check = guide(tmp_path, 2, read, 1, pin, "y+", params=["inspect"])
    assert "外部摘要 MATCH" in check.stdout and "历史 VERIFIED" in check.stdout
    assert "变化 resolved" in check.stdout
    bad = guide(tmp_path, 2, read, 1, "0" * 64, "y+", params=["inspect"])
    assert not bad.stdout and "EXPECT_MISMATCH" in bad.stderr
    assert state == inventory(read)


@pytest.mark.parametrize("authorization", ["", "confirm", "run", "RUN"])
def test_connect_requires_literal_run_and_respects_strict_build(tmp_path, authorization):
    fields = form(tmp_path)
    state = inventory(tmp_path)
    gate = authorization == "RUN"
    result = guide(
        tmp_path,
        2 if gate else 0,
        fields["images"],
        fields["ref_program"],
        fields["cand_program"],
        "5 4 | output with spaces",
        authorization,
        params=["connect"],
        extra={"PIXELAUDIT_REQUIRE_BUILD": "1"} if gate else {},
    )
    assert result.stderr.count("SHA-256") == 2
    assert "输入 RUN 确认执行" in result.stderr and "output with spaces" in result.stderr
    assert inventory(tmp_path) == state


def test_empty_and_existing_form_are_data_only(tmp_path):
    fields = form(tmp_path)
    path = tmp_path / "现场 模板.json"
    options = ["connect", "--form", path]
    state = inventory(tmp_path)
    before_call = os.umask(0)
    try:
        guide(tmp_path, 0, "q", params=options)
    finally:
        os.umask(before_call)
    assert set(inventory(tmp_path)) - set(state) == {path.relative_to(tmp_path)}
    assert path.stat().st_mode & 0o077 == 0
    assert load(path) == {k: 0 if k in ("width", "height") else "" for k in fields}
    path.write_text(json.dumps(fields))
    before_read = inventory(tmp_path)
    result = guide(tmp_path, 0, "q", params=options)
    assert "输入 RUN" in result.stderr and result.stderr.count("SHA-256") == 2
    assert inventory(tmp_path) == before_read
    link = tmp_path / "link"
    link.symlink_to(path)
    proc = guide(tmp_path, 2, "RUN", params=["connect", "--form", link])
    assert "输入 RUN" not in proc.stderr
    assert sha(path.read_bytes()) == before_read[path.relative_to(tmp_path)]


@pytest.mark.parametrize(
    "malformation", ["duplicate", "authorization", "sequence", "exec", "control", "oversize"]
)
def test_form_never_supplies_consent_or_a_command(tmp_path, malformation):
    fields = form(tmp_path)
    value = json.dumps(fields)
    if malformation == "duplicate":
        value = '{"width":1,' + value[1:]
    if malformation == "authorization":
        value = json.dumps(fields | {"run": "RUN"})
    if malformation == "sequence":
        value = json.dumps(list(fields.values()))
    if malformation == "exec":
        value = json.dumps(fields | {"command": "touch EXECUTED"})
    if malformation == "control":
        value = json.dumps(fields | {"out": "new\nRUN"})
    if malformation == "oversize":
        value += " " * 65536
    path = tmp_path / "template.json"
    path.write_text(value)
    state = inventory(tmp_path)
    result = guide(
        tmp_path,
        2 if malformation in ("oversize", "control") else 0,
        "RUN",
        params=["connect", "--form", path],
    )
    assert "输入 RUN 确认执行" not in result.stderr
    assert state == inventory(tmp_path)


def test_one_bad_field_can_be_fixed_in_place(tmp_path):
    fields = form(tmp_path)
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(fields | {"ref_program": "missing"}))
    original = inventory(tmp_path)
    result = guide(tmp_path, 0, fields["ref_program"], "n", params=["connect", "--form", path])
    assert result.stderr.count("重新输入") == 1
    assert "输入 RUN 确认执行" in result.stderr
    assert original == inventory(tmp_path)
