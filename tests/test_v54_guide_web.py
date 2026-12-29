import subprocess


def test_export_has_local_only_command_editor(tmp_path):
    from test_protocol import BIN

    from integration.public.records import fixture

    private = fixture(tmp_path / "敏感 路径")
    page = tmp_path / "审计"
    proc = subprocess.run(
        [BIN, "compare", "--batch", private, "-o", page], capture_output=True, timeout=20
    )
    assert proc.returncode == 1
    data = (page / "index.html").read_text()
    assert "只看异常" in data and "查看全部" in data and "复制复验命令" in data
    assert "connect-src 'none'" in data and str(private) not in data
