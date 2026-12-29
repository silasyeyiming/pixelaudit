"""Exercise the public prompts. Nothing is executed from a data directory."""

import os
import select
import shlex
import shutil
import subprocess
import time

import pytest
from test_protocol import BIN
from test_v5_guide import replace_after_preview

from integration.public.assertions import views
from integration.public.records import digest, fixture, inventory, load, save


def invoke(root, expected, *command, lines=(), env=None):
    result = subprocess.run(
        [BIN, *map(str, command)],
        input="".join(f"{v}\n" for v in lines),
        capture_output=True,
        text=True,
        cwd=root,
        timeout=20,
        env=env,
    )
    assert result.returncode == expected, (result.returncode, result.stderr)
    return result


def guide(root, expected, *lines):
    return invoke(root, expected, "guide", lines=lines).stderr


def summary(text):
    result = text.split("── 可复制的脱敏结论 ──\n", 1)[1].split("── 脱敏结论结束", 1)[0]
    assert all(
        t not in result
        for t in ("case-A", "case-B", "/Users/", "/home/", "机密", "touch", "私有目录")
    )
    return result


def snippet(text, label):
    return text.split(label + "\n", 1)[1].splitlines()[0]


def run_copy(root, command, expected, *args):
    # Never run operands assembled from report text. These exact arguments
    # are test-owned, including the literal quote and fake substitution.
    assert shlex.split(command) == [str(BIN), *map(str, args)]
    run = subprocess.run(["/bin/sh", "-c", command], cwd=root, capture_output=True, timeout=20)
    assert run.returncode == expected, run.stderr.decode()
    assert not (root / "EXECUTED").exists()


def test_ordinary_arrays_preflight_and_replay_with_shell_metacharacters(tmp_path):
    data = fixture(tmp_path / "机密 ' $(touch EXECUTED)")
    ref, cand = [data / role / "data/model_input-2.npy" for role in ("reference", "candidate")]
    original = inventory(data)
    dest = tmp_path / "反馈 ' $HOME.html"
    keys = [2, ref, cand, dest, "y"]
    text = guide(tmp_path, 1, *keys)
    assert len(keys) == 5 and text.count("确认执行") == 1
    preview = text.split("确认执行")[0]
    assert preview.count("形状 [1, 3, 2, 4] · 类型 float32 · 布局 NCHW") == 2
    (report,) = views(dest)
    block = summary(text)
    assert report["agent"]["status"] in block
    assert report["agent"]["next_step"] in block and report["agent"]["scope_note"] in block
    assert "最大绝对误差 0.5" in block and "首差" not in block
    cmd = snippet(text, "复制数组复查命令")
    run_copy(
        tmp_path,
        cmd,
        1,
        "diff",
        ref,
        cand,
        "--ref-layout",
        "nchw",
        "--cand-layout",
        "nchw",
        "--atol",
        "0.0",
        "--rtol",
        "0.0",
        "--explain",
        "-o",
        dest.with_suffix(".next.html"),
    )
    assert inventory(data) == original


def test_swap_and_change_only_one_field(tmp_path):
    data = fixture(tmp_path / "原记录")
    ref, cand = [data / role / "data/model_input-2.npy" for role in ("reference", "candidate")]
    first = tmp_path / "unused.html"
    chosen = tmp_path / "chosen.html"
    text = guide(tmp_path, 1, 2, cand, ref, first, "s", "o", chosen, "y")
    assert text.count("候选 NPY 文件") == text.count("参考 NPY 文件") == 1
    (report,) = views(chosen)
    assert report["agent"]["status"] == "DIFF"
    assert report["explain"]["ref_sha256"] == digest(ref)
    assert report["explain"]["cand_sha256"] == digest(cand)
    assert not first.exists()
    fixed = tmp_path / "fixed.html"
    text = guide(tmp_path, 0, 2, ref, cand, first, "c", "missing.npy", ref, "o", fixed, "y")
    assert text.count("参考 NPY 文件") == 1 and text.count("候选 NPY 文件") == 3
    assert text.count("重新输入") == 1 and "PASS" in summary(text)
    assert not first.exists()


def test_standard_recheck_command_uses_original_paths_including_quotes(tmp_path):
    data = fixture(tmp_path / "私有目录 ' $(touch EXECUTED)")
    correction = fixture(tmp_path / "新记录", state="fixed")
    old = tmp_path / "首轮 '$HOME"
    candidate = tmp_path / (old.name + "-candidate")
    shutil.copytree(correction / "candidate", candidate)
    before = inventory(data)
    text = guide(tmp_path, 1, 5, data, str(old) + "/", "y")
    cmd = snippet(text, "复制复验命令")
    new = tmp_path / (old.name + "-next")
    run_copy(
        tmp_path,
        cmd,
        0,
        "recheck",
        "--previous",
        old / "report.json",
        "--suite",
        data / "suite.json",
        "--policy",
        data / "policy.json",
        "--ref",
        data / "reference",
        "--originals",
        data / "originals",
        "--cand",
        candidate,
        "--explain",
        "-o",
        new,
    )
    assert load(new / "changes.json")["cases"][1]["change"] == "resolved"
    assert inventory(data) == before


def test_incomplete_keeps_final_input_and_known_difference_but_no_recheck(tmp_path):
    data = fixture(tmp_path / "机密", state="gap")
    dest = tmp_path / "gap"
    keys = [5, data, dest, "y"]
    text = guide(tmp_path, 2, *keys)
    assert len(keys) == 4
    (report,) = views(dest / "index.html")
    block = summary(text)
    for word in (
        "本批暂不放行",
        "2 例中 1 例确认差异，1 例缺证",
        "候选 decoded MISSING",
        "最终输入 PASS",
        "最终输入 DIFF",
        report["agent"]["next_step"],
    ):
        assert word in block
    assert "复制复验命令" not in text and "不能作为复验基线" in text
    assert str(data) not in (dest / "index.html").read_text()


def reports(root):
    before = fixture(root / "old")
    after = fixture(root / "current", state="fixed")
    prev = root / "previous"
    invoke(root, 1, "compare", "--batch", before, "-o", prev)
    return before, after, prev / "report.json"


@pytest.mark.parametrize("which", [2, 3])
def test_guide_recheck_then_independent_read_only_verification(tmp_path, which):
    before, after, old = reports(tmp_path)
    original = inventory(tmp_path)
    previous = old if which == 2 else before / "candidate"
    keys = (5, after, "review", which, previous, "y")
    text = guide(tmp_path, 0, *keys)
    assert len(keys) == 6 and text.count("确认执行") == 2
    assert "恢复 #2" in summary(text)
    assert ("引用旧报告，未重读旧附件" if which == 2 else "重算旧候选") in text
    result = tmp_path / "review"
    assert all(inventory(tmp_path)[p] == v for p, v in original.items())
    pin = digest(result / "review.json")
    assert pin in text
    result = result.rename(tmp_path / "搬移 结果")
    if which == 3:
        assert (result / "previous.json").read_bytes() == old.read_bytes()
        assert (result / "previous-attachments.json").is_file()
        old = result / "previous.json"
    before.rename(tmp_path / "gone")
    after.rename(tmp_path / "moved")
    unchanged = inventory(tmp_path)
    content = invoke(
        tmp_path,
        0,
        "guide",
        lines=[6, result, 8, "#2", "e", "xyz", pin.upper(), "p", "missing", old, "y"],
    )
    direct = invoke(
        tmp_path, 0, "inspect", result, "--sample", "2", "--expect", pin, "--previous", old
    )
    assert content.stdout == direct.stdout
    assert content.stderr.count("重新输入") == 3
    assert all(
        s in content.stdout
        for s in ("外部摘要 MATCH", "历史 VERIFIED", "不重读实物", "#2", "变化 resolved")
    )
    skipped = invoke(tmp_path, 0, "guide", lines=[6, result, "", "s", "a", "y"])
    assert "历史 UNVERIFIED" in skipped.stdout and "变化 resolved" not in skipped.stdout
    assert "#1" in skipped.stdout and "#2" in skipped.stdout
    bad = invoke(tmp_path, 2, "guide", lines=[6, result, "a", "e", "0" * 64, "y"])
    assert "EXPECT_MISMATCH" in bad.stderr and not bad.stdout
    assert inventory(tmp_path) == unchanged


@pytest.mark.parametrize("which", [2, 3])
def test_bind_approved_history_even_when_replacement_is_equivalent(tmp_path, which):
    before, after, old = reports(tmp_path)
    path = old if which == 2 else before / "candidate"
    member = old if which == 2 else path / "run.json"
    code, error = replace_after_preview(
        tmp_path,
        {member: member.read_bytes() + b"\n"},
        (5, after, "unpublished", which, path),
        confirmations=2,
    )
    assert code == 2 and "重新" in error
    assert not (tmp_path / "unpublished").exists()


def test_one_bad_history_field_does_not_drop_the_new_batch(tmp_path):
    before, after, old = reports(tmp_path)
    invalid = load(old)
    invalid["engine_version"] = "0.1.0-alpha.4"
    save(tmp_path / "wrong.json", invalid)
    text = guide(tmp_path, 0, 5, after, "recheck", 2, "wrong.json", old, "y")
    assert "同版重建" in text and text.count("标准批次目录") == 1
    text = guide(tmp_path, 0, 5, after, "second", 3, after / "candidate", before / "candidate", "y")
    assert "不同跑次" in text and text.count("标准批次目录") == 1


@pytest.mark.parametrize("last", ["q", "n", "y", "", "RUN "])
def test_source_launch_needs_explicit_trust_and_confirmation(tmp_path, last):
    data = fixture(tmp_path / "images")
    marker = tmp_path / "EXECUTED"
    app = tmp_path / "trusted-example"
    app.write_text("#!/bin/sh\ntouch EXECUTED\nexit 3\n")
    app.chmod(0o700)
    # A strict build requirement must prevent the live programs from
    # starting even when the user has supplied a valid RUN confirmation.
    env = dict(os.environ, PIXELAUDIT_REQUIRE_BUILD="1") if last.strip() == "RUN" else None
    proc = invoke(
        tmp_path,
        2 if env else 0,
        "guide",
        lines=[4, "pair", data / "originals", app, app, "4 2", "new", last],
        env=env,
    )
    assert not marker.exists() and not (tmp_path / "new").exists()
    assert "确认执行" in proc.stderr and "SHA-256" in proc.stderr
    if env:
        assert "构建" in proc.stderr
    else:
        assert "取消" in proc.stderr


def test_source_program_changed_before_authorization_is_not_run(tmp_path):
    records = fixture(tmp_path / "records")
    app = tmp_path / "entry"
    app.write_text("#!/bin/sh\ntouch EXECUTED\nexit 9\n")
    app.chmod(0o700)
    keys = [4, "pair", records / "originals", app, app, "4 2", "new"]
    with subprocess.Popen(
        [BIN, "guide"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tmp_path,
    ) as child:
        try:
            child.stdin.write(("".join(f"{line}\n" for line in keys)).encode())
            child.stdin.flush()
            seen = bytearray()
            deadline = time.monotonic() + 10
            while "输入 RUN 确认执行".encode() not in seen:
                assert select.select([child.stderr], [], [], max(0, deadline - time.monotonic()))[0]
                chunk = os.read(child.stderr.fileno(), 8192)
                assert chunk
                seen.extend(chunk)
            app.write_text("#!/bin/sh\ntouch EXECUTED\nexit 8\n")
            out, err = child.communicate(b"RUN\n", timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    assert child.returncode == 2 and not out and "HASH" in err.decode()
    assert not (tmp_path / "EXECUTED").exists() and not (tmp_path / "new").exists()
