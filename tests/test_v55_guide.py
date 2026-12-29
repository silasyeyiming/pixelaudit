"""Exercise the real wizard, including cancellation and correction, with no project dependencies."""

import os
import select
import shutil
import subprocess
import time

import pytest
from PIL import Image
from test_protocol import BIN, Pair, load, sha, write


def mixed_batch(root):
    """A synthetic small batch. Different sample orders in every manifest."""
    records = Pair(root, ids=tuple(f"private-local-{n}" for n in range(5)))
    original = root / "originals"
    original.mkdir()
    records.policy["atol"] = 2.0**-20
    for i, name in enumerate(records.ids):
        png = original / (name + ".png")
        Image.fromarray(records.image(i)).save(png)
        checksum = sha(png.read_bytes())
        records.suite["cases"][i]["source_sha256"] = checksum
        for side in ("r", "c"):
            records.item(side, i)["source_sha256"] = checksum
    prior = records.tensor()
    prior[0, 2, 1, 3] = 0.375
    records.put("c", "model_input", prior, 3)
    records.item("c", 0)["stages"]["model_input"]["channels"] = "BGR"
    records.runs["r"]["cases"] = records.runs["r"]["cases"][2:] + records.runs["r"]["cases"][:2]
    records.prepare()
    shutil.copytree(root / "c", root / "previous")
    old = load(root / "previous/run.json")
    old["run_id"] = "prior"
    old["cases"].reverse()
    write(root / "previous/run.json", old)
    records.item("c", 0)["stages"]["model_input"]["channels"] = "RGB"
    current = records.tensor()
    current[0, 1, 1, 0] = 2.0**-21
    current[0, 0, 3, 2] = 0.125
    records.put("c", "model_input", current, 1)
    del records.item("c", 2)["stages"]["decoded"]
    prior[0, 2, 1, 3] = 0.0625
    records.put("c", "model_input", prior, 3)
    boundary = records.tensor()
    boundary[0, 0, 2, 1] = 2**-20
    records.put("c", "model_input", boundary, 4)
    records.prepare()
    for short, name in (("r", "reference"), ("c", "candidate")):
        (root / short).rename(root / name)
    return root


def inventory(root):
    return {p.relative_to(root): sha(p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def before(root, batch):
    args = ["compare"]
    for key, item in (
        ("suite", "suite.json"),
        ("policy", "policy.json"),
        ("ref", "reference"),
        ("cand", "previous"),
        ("originals", "originals"),
    ):
        args.extend(("--" + key, batch / item))
    proc = subprocess.run([BIN, *args, "-o", "first"], cwd=root, capture_output=True, timeout=25)
    assert proc.returncode == 1 and load(root / "first/report.json")["status"] == "DIFF"
    return root / "first/report.json"


def guide(root, code, *lines, params=(), extra=None):
    proc = subprocess.run(
        [BIN, "guide", *params],
        input="".join(f"{line}\n" for line in lines),
        text=True,
        capture_output=True,
        cwd=root,
        timeout=20,
        env=dict(os.environ, **(extra or {})),
    )
    assert proc.returncode == code, proc
    return proc


@pytest.mark.parametrize("key", ["5r", "5p"])
def test_verified_shortcuts_retain_confirmation_and_historical_scope(tmp_path, key):
    data = mixed_batch(tmp_path / "私有 ' $(touch EXECUTED) 记录")
    previous = before(tmp_path, data) if key == "5p" else data / "previous"
    start = inventory(tmp_path)
    # Launch and 5 answers. An incomplete batch remains incomplete on readback.
    entries = [key, data, "-复核", previous]
    for cancel in ([], ["q"], ["n"]):
        assert "已取消" in guide(tmp_path, 0, *entries, *cancel).stderr
        assert inventory(tmp_path) == start
    result = guide(tmp_path, 2, *entries, "y")
    assert result.stderr.count("确认执行") == 1
    assert (
        "重算旧候选" in result.stderr
        if key == "5r"
        else "引用旧报告，未重读旧附件" in result.stderr
    )
    assert all(
        phrase in result.stderr for phrase in ("#3 INCOMPLETE", "恢复 #1", "新增 #2", "持续 #4")
    )
    out = tmp_path / "-复核"
    pin = sha((out / "review.json").read_bytes())
    assert pin in result.stderr
    assert previous.is_file() or (out / "previous-attachments.json").is_file()
    assert all(inventory(tmp_path)[f] == value for f, value in start.items())
    assert not (tmp_path / "EXECUTED").exists()

    # The receiver has only a relocated archive and the sender's separate pin.
    folder = out.rename(tmp_path / "只读 复验")
    data.rename(tmp_path / "原材料已下线")
    archive = inventory(folder)
    for path in folder.iterdir():
        if path.is_file():
            path.chmod(0o400)
    keys = ["6v", folder, "#1", pin]
    verified = guide(tmp_path, 2, *keys, "y+")
    assert all(
        item in verified.stdout
        for item in ("不重读实物", "外部摘要 MATCH", "历史 VERIFIED", "#1", "变化 resolved")
    )
    skipped = guide(tmp_path, 2, *keys, "y")
    assert "历史 UNVERIFIED" in skipped.stdout and "变化 resolved" not in skipped.stdout
    wrong = guide(tmp_path, 2, *keys[:-1], "0" * 64, "y+")
    assert "EXPECT_MISMATCH" in wrong.stderr and not wrong.stdout
    assert inventory(folder) == archive


def test_shortcuts_correct_only_one_field_and_never_invent_a_baseline(tmp_path):
    data = mixed_batch(tmp_path / "资料")
    proc = guide(tmp_path, 2, "5r", data, "archive", "no such file", data / "previous", "y")
    assert proc.stderr.count("重新输入") == 1
    assert proc.stderr.count("标准批次目录") == 1
    out = tmp_path / "archive"
    pin = sha((out / "review.json").read_bytes())
    result = guide(tmp_path, 2, "6v", out, 6, 2, "invalid", pin, "y+")
    assert result.stderr.count("重新输入") == 2
    assert "历史 VERIFIED" in result.stdout
    (out / "previous.json").rename(tmp_path / "moved-report.json")
    result = guide(tmp_path, 0, "6v", out, 2, pin, "y+", "q")
    assert "没有可读的 previous.json" in result.stderr and not result.stdout


def prefill(root):
    original = mixed_batch(root / "records") / "originals"
    params = ["pair", "--images", original]
    for name in ("ref", "cand"):
        app = root / (name + " ' $(touch INJECTED)")
        app.write_text("#!/bin/sh\ntouch EXECUTED\nexit 9\n")
        app.chmod(0o700)
        params.extend(("--" + name + "-program", app))
    return params + ["--width", "5", "--height", "4", "-o", "fresh"]


def test_source_information_shortcut_is_strictly_read_only(tmp_path):
    params = prefill(tmp_path)
    before_run = inventory(tmp_path)
    # An accidental multi-line paste including the execution token still
    # cannot turn the information-only route into an execution request.
    proc = guide(tmp_path, 0, "4i", "pair", *params[2:7:2], "5 4", params[-1], "RUN")
    assert "4i" in proc.stderr.partition("请选择")[0]
    assert "未执行项目代码" in proc.stderr and "pixelaudit guide pair" in proc.stderr
    assert "job.tensor(tensor)" in proc.stderr and "job.tensor(input.data()" in proc.stderr
    assert "已有两个可信入口" not in proc.stderr and "输入 RUN 确认" not in proc.stderr
    assert not proc.stdout and inventory(tmp_path) == before_run
    assert not (tmp_path / "fresh").exists()


@pytest.mark.parametrize("last", ["", "q", "n", "y", "run", "RUN"])
def test_prefill_requires_both_entries_and_strict_build_gate(tmp_path, last):
    params = prefill(tmp_path)
    before_run = inventory(tmp_path)
    build = last == "RUN"
    proc = guide(
        tmp_path,
        2 if build else 0,
        last,
        params=params,
        extra={"PIXELAUDIT_REQUIRE_BUILD": "1"} if build else None,
    )
    assert ("构建" if build else "取消") in proc.stderr
    assert proc.stderr.count("SHA-256") == 2
    assert "输入 RUN 确认执行" in proc.stderr
    assert inventory(tmp_path) == before_run and not (tmp_path / "fresh").exists()


def test_prefilled_bad_path_stays_in_confirmation_flow(tmp_path):
    params = prefill(tmp_path)
    params[6] = params[2] / "untrusted"
    params[6].write_text("#!/bin/sh\ntouch EXECUTED\n")
    params[6].chmod(0o700)
    state = inventory(tmp_path)
    proc = guide(tmp_path, 0, params[4], "q", params=params)
    assert "图片材料目录外" in proc.stderr
    assert proc.stderr.count("重新输入") == 1 and proc.stderr.count("SHA-256") == 2
    assert inventory(tmp_path) == state


def test_prefilled_program_swapped_before_confirmation_does_not_run(tmp_path):
    params = prefill(tmp_path)
    child = subprocess.Popen(
        [BIN, "guide", *params],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    with child:
        try:
            preview = bytearray()
            deadline = time.monotonic() + 10
            while "输入 RUN 确认执行".encode() not in preview:
                assert select.select([child.stderr], [], [], max(0, deadline - time.monotonic()))[0]
                chunk = os.read(child.stderr.fileno(), 8192)
                assert chunk, preview.decode()
                preview.extend(chunk)
            params[6].write_text("#!/bin/sh\ntouch EXECUTED\nexit 7\n")
            out, err = child.communicate(input=b"RUN\n", timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
    assert child.returncode == 2 and not out and b"HASH" in err
    assert not (tmp_path / "EXECUTED").exists() and not (tmp_path / "fresh").exists()
