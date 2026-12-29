"""The requested capture scope must be visible before a literal RUN."""

import pytest
from test_v55_guide import guide, inventory, prefill


@pytest.mark.parametrize("answer", ["q", "Run", None])
@pytest.mark.parametrize("connect", [False, True])
def test_export_scope_shown_before_execution(tmp_path, connect, answer):
    args = prefill(tmp_path)
    before = inventory(tmp_path)
    params = ["connect"] if connect else args
    words = [*args[2:7:2], "5 4 | fresh"] if connect else []
    if answer is not None:
        words.append(answer)
    p = guide(tmp_path, 0, *words, params=params)
    notice, gate, _ = p.stderr.partition("输入 RUN 确认执行")
    assert gate and notice.count("SHA-256") == 2
    scoped = notice.rsplit("SHA-256", 1)[1]
    if connect:
        assert "仅请求输入" in scoped and "旧程序" in scoped
        assert "Input-only request" in scoped
        assert "未限制生产者导出范围" not in scoped
    else:
        assert "未限制生产者导出范围" in scoped
        assert "Exports are unrestricted" in scoped
    assert "中间" in scoped and "取消" in scoped
    assert inventory(tmp_path) == before
    assert not (tmp_path / "EXECUTED").exists()


def test_read_only_hook_warning_precedes_pair_example(tmp_path):
    p = guide(tmp_path, 0, "4i", "RUN")
    pre, example, _ = p.stderr.partition("./pixelaudit guide pair --images")
    assert example and "不会限制导出" in pre
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("quote", ['"', "'"])
def test_quote_pair_in_joined_prompt_is_same_as_separate_path(tmp_path, quote):
    args = prefill(tmp_path)
    before = inventory(tmp_path)
    name = "-my test $(touch INJECTED)"
    pasted = f"{quote}{name}{quote}"
    for lines in [("5 4", pasted), (f"5 4 | {pasted}",)]:
        result = guide(tmp_path, 0, *args[2:7:2], *lines, "q", params=["connect"])
        assert f"输出  {name} ·" in result.stderr
        assert "输入 RUN 确认执行" in result.stderr
        assert inventory(tmp_path) == before

    # Direct argv and form paths are already literal data, unlike pasted text.
    result = guide(tmp_path, 0, "q", params=[*args[:-1], pasted])
    assert f"输出  {pasted} ·" in result.stderr
    assert inventory(tmp_path) == before
