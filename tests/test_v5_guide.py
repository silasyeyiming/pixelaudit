"""Black-box guide checks. Replace inputs only after the actual approval prompt."""

import json
import os
import select
import shutil
import subprocess
import time

import numpy as np
import pytest
from test_protocol import BIN, Pair, sha, write

from integration.public.assertions import batch_args, exported, invoke, views


def lines(*values):
    return "".join(f"{value}\n" for value in values)


def replace_after_preview(root, changed, answers, *, expected="atol=0.000001", confirmations=1):
    # Never sleep to guess when the binary has read the manifests. A pipe
    # and the flushed confirmation prompt bound the two phases exactly.
    with subprocess.Popen(
        [BIN, "guide"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        try:
            child.stdin.write(lines(*answers).encode())
            child.stdin.flush()
            deadline = time.monotonic() + 10
            preview = bytearray()
            while preview.count("确认执行".encode()) < confirmations:
                assert select.select([child.stderr], [], [], max(0.0, deadline - time.monotonic()))[
                    0
                ]
                part = os.read(child.stderr.fileno(), 8192)
                assert part, preview.decode()
                preview.extend(part)
            assert expected in preview.decode().split("确认执行")[-2]
            replacements = {}
            for path, obj in changed.items():
                staged = root / "replacement"
                if isinstance(obj, bytes):
                    staged.write_bytes(obj)
                else:
                    write(staged, obj)
                replacements[path] = sha(staged.read_bytes())
                staged.replace(path)
            out, err = child.communicate(input=b"y\n", timeout=15)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    (root / "guide.stderr").write_bytes(preview + err)
    (root / "guide.stdout").write_bytes(out)
    assert all(sha(p.read_bytes()) == digest for p, digest in replacements.items())
    return child.returncode, err.decode()


@pytest.mark.parametrize("target", ["policy", "r", "c", "suite"])
def test_binds_the_four_approved_manifests(tmp_path, target):
    p = Pair(tmp_path)
    delta = p.tensor()
    delta[0, 1, 2, 3] = 0.000005
    p.put("c", "model_input", delta)
    p.prepare()
    args = batch_args(tmp_path)
    control = json.loads(invoke(tmp_path, 1, "compare", *args, "--agent", "-o", "control").stdout)
    assert control["cases"][0]["stages"]["model_input"]["metrics"]["different_elements"] == 1
    if target == "policy":
        changed = {tmp_path / "policy.json": dict(p.policy, atol=1.0)}
    elif target == "suite":
        # Give the replacement a coherent pair of manifests. A plain suite
        # digest error would only exercise existing cross-file validation.
        suite = dict(p.suite, suite_id="other")
        digest = write(tmp_path / "replacement-suite", suite)
        changed = {tmp_path / "suite.json": suite}
        for side in ("r", "c"):
            changed[tmp_path / side / "run.json"] = dict(p.runs[side], suite_sha256=digest)
    else:
        # The replacement array already exists. Only run.json changes on disk.
        peer = "r" if target == "c" else "c"
        meta = p.item(peer)["stages"]["model_input"]
        file = "data/replacement.npy"
        shutil.copyfile(tmp_path / peer / meta["file"], tmp_path / target / file)
        p.item(target)["stages"]["model_input"] = dict(meta, file=file)
        changed = {tmp_path / target / "run.json": p.runs[target]}
    rc, err = replace_after_preview(tmp_path, changed, (3, *args[1::2], "review"))
    # Independently show the substitute was otherwise valid, and that it
    # would silently turn DIFF into PASS for the policy or either run.
    after = 1 if target == "suite" else 0
    invoke(tmp_path, after, "compare", *args, "--agent", "-o", "replacement-result")
    assert rc == 2 and not (tmp_path / "review").exists(), (rc, err)
    assert "重新" in err and not list(tmp_path.glob(".pixelaudit-*"))


def arrays(root, reference=0.0):
    a = np.full((1, 3, 2, 5), reference, dtype="<f4")
    b = a.copy()
    b[0, 1, 0, 1] += 0.000005
    paths = [root / "参考 数组.npy", root / "候选 数组.npy"]
    for path, arr in zip(paths, [a, b], strict=True):
        np.save(path, arr, allow_pickle=False)
    return paths


@pytest.mark.parametrize("target", ["left", "right", "both-types", "mixed-types"])
def test_binds_the_approved_arrays(tmp_path, target):
    left, right = arrays(tmp_path)
    byte_path = tmp_path / "byte.npy"
    np.save(byte_path, np.zeros((1, 3, 2, 5), dtype="u1"))
    if target == "mixed-types":
        right.write_bytes(byte_path.read_bytes())
    changed = {
        "left": {left: right.read_bytes()},
        "right": {right: left.read_bytes()},
        "both-types": {p: byte_path.read_bytes() for p in (left, right)},
        "mixed-types": {left: byte_path.read_bytes()},
    }[target]
    settings = [] if target == "mixed-types" else ["t", "0.000001", "0"]
    expected = "atol=0.000001" if settings else "atol=0"
    run = ["diff", left, right, "--agent", "--atol", "0.000001" if settings else "0"]
    invoke(tmp_path, 1, *run)
    rc, err = replace_after_preview(
        tmp_path,
        changed,
        (2, left, right, "review.html", *settings),
        expected=expected,
        confirmations=2 if settings else 1,
    )
    invoke(tmp_path, 0, *run)
    assert rc == 2 and "重新" in err, (rc, err)
    assert not (tmp_path / "review.html").exists() and not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize(
    "atol,rtol,reference,rc",
    [(0, 0, 0, 1), (0.00001, 0, 0, 0), (0, 0.00001, 1, 0), (0, 0.00001, 0, 1)],
)
def test_exact_or_explicit_rule_matches_all_entries(tmp_path, atol, rtol, reference, rc):
    inputs = arrays(tmp_path, reference)
    original = [sha(path.read_bytes()) for path in inputs]
    raw = ["diff", *inputs, "--atol", atol, "--rtol", rtol]
    formal = invoke(tmp_path, rc, *raw, "--json").stdout
    brief = json.loads(invoke(tmp_path, rc, *raw, "--agent").stdout)
    assert brief["metrics"]["different_elements"] == rc
    assert (brief["atol"], brief["rtol"]) == (atol, rtol)
    target = tmp_path / "report.html"
    options = ["t", atol, rtol] if atol or rtol else []
    result = invoke(tmp_path, rc, "guide", stdin=lines(2, *inputs, target, *options, "y"))
    assert target.is_file(), result.stderr.decode()
    (view,) = views(target)
    assert exported(view) == formal and view["agent"] == brief
    transcript = result.stderr.decode()
    assert transcript.count("确认执行") == (2 if options else 1)
    final = transcript.split("确认执行")[-2]
    assert f"atol={atol:.5f}".rstrip("0").rstrip(".") in final
    assert f"rtol={rtol:.5f}".rstrip("0").rstrip(".") in final
    assert original == [sha(path.read_bytes()) for path in inputs]


@pytest.mark.parametrize("answers", [("t",), ("t", "q"), ("t", "1", "q"), ("t", "1", "0", "n")])
def test_cancel_or_eof_during_rule_selection(tmp_path, answers):
    inputs = arrays(tmp_path)
    output = tmp_path / "absent.html"
    child = invoke(tmp_path, 0, "guide", stdin=lines(2, *inputs, output, *answers))
    assert "取消" in child.stderr.decode() and not output.exists()


def test_invalid_tolerances_retry_then_allow_reset(tmp_path):
    inputs = arrays(tmp_path)
    output = tmp_path / "review.html"
    stdin = lines(
        2,
        *inputs,
        output,
        "t",
        "-1",
        "nan",
        "invalid",
        "0.1",
        "inf",
        "1e300",
        "0",
        "t",
        "0",
        "0",
        "y",
    )
    rc = invoke(tmp_path, 1, "guide", stdin=stdin)
    transcript = rc.stderr.decode()
    assert transcript.count("重新输入") >= 5 and transcript.count("确认执行") == 3
    (view,) = views(output)
    assert view["agent"]["atol"] == view["agent"]["rtol"] == 0
    assert view["agent"]["status"] == "DIFF"


def test_only_float_arrays_offer_custom_tolerances(tmp_path):
    pair = Pair(tmp_path)
    pair.prepare()
    left, right = [tmp_path / side / "data/decoded-None.npy" for side in ("r", "c")]
    for answers in [(2, left, right), (3, *batch_args(tmp_path)[1::2])]:
        rejected = tmp_path / "no-custom-rule"
        child = invoke(tmp_path, 0, "guide", stdin=lines(*answers, rejected, "t", 1, 1, "y"))
        assert "输入 t" not in child.stderr.decode() and not rejected.exists()
    target = tmp_path / "bytes.html"
    text = invoke(tmp_path, 0, "guide", stdin=lines(2, left, right, target, "y")).stderr.decode()
    assert "uint8" in text
    (view,) = views(target)
    assert view["agent"]["atol"] == view["agent"]["rtol"] == 0


def test_explicit_layout_before_optional_rule(tmp_path):
    a, b = tmp_path / "a.npy", tmp_path / "b.npy"
    values = np.zeros((1, 3, 4, 3), dtype="<f4")
    np.save(a, values)
    values[0, 1, 2, 0] = 0.000005
    np.save(b, values)
    result = tmp_path / "report.html"
    stdin = lines(2, a, b, result, "NHWC", "2", "T", "1e-5", 0, "Y")
    text = invoke(tmp_path, 0, "guide", stdin=stdin).stderr.decode()
    assert text.count("歧义") == 2 and text.count("确认执行") == 2
    (view,) = views(result)
    assert view["agent"]["ref_layout"] == view["agent"]["cand_layout"] == "NHWC"
    assert view["agent"]["atol"] == 0.00001 and view["agent"]["status"] == "PASS"
