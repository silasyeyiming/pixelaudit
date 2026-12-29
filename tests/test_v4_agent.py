"""Independent array and command-failure oracles. Never use the brief as expected data."""

import json
from pathlib import Path

import numpy as np
import pytest
from test_protocol import Pair

from integration.public.assertions import (
    SECRET,
    agent,
    batch_args,
    exported,
    invoke,
    parse,
    views,
)


def save(root, name, x):
    path = root / f"{SECRET} {name}.npy"
    np.save(path, x, allow_pickle=False)
    return path


def test_precise_default_and_nonzero_peak_below_tolerance(tmp_path):
    a = np.zeros((1, 3, 2, 4), dtype="<f4")
    b = a.copy()
    b[0, 2, 0, 1] = 0.125
    b[0, 0, 1, 0] = 0.25
    left, right = save(tmp_path, "left", a), save(tmp_path, "right", b)
    for atol, status, n, first in [
        (None, "DIFF", 2, [1, 0, 2]),
        ("0.125", "DIFF", 1, [0, 1, 0]),
        ("0.25", "PASS", 0, None),
    ]:
        opts = ("--atol", atol) if atol else ()
        target = tmp_path / f"{SECRET} {atol}.html"
        brief = agent(tmp_path, "diff", status, left, right, *opts, "-o", target)
        assert brief["scope"] == "arrays" and brief["comparable"] is True
        assert (brief["atol"], brief["rtol"]) == (float(atol or "0"), 0)
        for side in ("ref", "cand"):
            assert brief[side + "_shape"] == [1, 3, 2, 4]
            assert brief[side + "_layout"] == "NCHW" and brief[side + "_dtype"] == "<f4"
        assert brief["first_at_xyc"] == first
        assert brief["metrics"] == dict(
            different_elements=n,
            different_pixels=n,
            max_abs=0.25,
            mean_abs=0.375 / 24,
            max_at_xyc=[0, 1, 0],
        )
        (view,) = views(target)
        assert view["agent"] == brief
        legacy = invoke(tmp_path, 1 if n else 0, "diff", left, right, *opts, "--json")
        assert exported(view) == legacy.stdout
        assert parse(legacy.stdout)["result"]["metrics"] == brief["metrics"]
    ok = agent(tmp_path, "diff", "PASS", left, left)
    assert ok["first_at_xyc"] is None and ok["metrics"]["max_at_xyc"] is None
    assert ok["metrics"]["different_pixels"] == ok["metrics"]["different_elements"] == 0


def test_compatible_order_is_not_a_verdict_or_semantics(tmp_path):
    a = np.array([[[11, 83, 211], [2, 8, 128]]], np.uint8)
    left, right = save(tmp_path, "l", a), save(tmp_path, "r", a[:, :, ::-1].copy())
    target = tmp_path / "local.html"
    brief = agent(
        tmp_path,
        "diff",
        "DIFF",
        left,
        right,
        "--atol",
        "255",
        "--rtol",
        "10",
        "--preview",
        "local",
        "-o",
        target,
    )
    assert brief["compatible_candidate_orders"] == [[2, 1, 0]]
    assert brief["codes"] == ["VALUE"] and brief["metrics"]["different_pixels"] == 2
    assert brief["metrics"]["different_elements"] == 4
    assert brief["metrics"]["max_at_xyc"] == [0, 0, 0]
    assert brief["atol"] == brief["rtol"] == 0
    assert any(word in brief["next_step"] for word in ("假设", "候选", "相容", "可能"))
    (view,) = views(target, local=True)
    assert view["agent"] == brief
    assert view["preview"]["items"]["array/model_input"]["pixels"]["data"]
    raw = parse(exported(view))
    assert (raw["atol"], raw["rtol"]) == (255, 10)  # Original CLI parameters remain in legacy JSON.
    assert raw["result"]["metrics"] == brief["metrics"]


@pytest.mark.parametrize(
    "mismatch,code", [("shape", "SHAPE"), ("dtype", "ABI"), ("layout", "ABI"), ("nan", "NONFINITE")]
)
def test_no_comparison_means_no_fake_zero(tmp_path, mismatch, code):
    a = np.zeros((1, 3, 2, 4), dtype="<f4")
    b = a.copy()
    opts = ()
    if mismatch == "shape":
        b = b[:, :, :1, :].copy()
    elif mismatch == "dtype":
        b = b.astype("u1")
    elif mismatch == "layout":
        a = b = np.zeros((1, 3, 4, 3), dtype="<f4")
        opts = ("--ref-layout", "nchw", "--cand-layout", "nhwc")
    else:
        a[0, 0, 0, 0] = b[0, 0, 0, 0] = np.nan
    left, right = save(tmp_path, "l", a), save(tmp_path, "r", b)
    if mismatch == "layout":
        agent(tmp_path, "diff", "ERROR", left, right, error="INVALID_ARGUMENT")
        explicit = agent(tmp_path, "diff", "PASS", left, right, "--layout", "nhwc")
        assert explicit["ref_layout"] == explicit["cand_layout"] == "NHWC"
    brief = agent(tmp_path, "diff", "DIFF", left, right, *opts)
    assert brief["codes"] == [code] and brief["comparable"] is False
    assert brief["metrics"] is None and brief["first_at_xyc"] is None
    assert brief["ref_shape"] == list(a.shape) and brief["cand_shape"] == list(b.shape)
    assert brief["compatible_candidate_orders"] == []


@pytest.mark.parametrize("failure", ["missing", "truncated", "invalid", "link", "object"])
def test_npy_input_errors_do_not_disclose_or_commit(tmp_path, failure):
    left = save(tmp_path, "l", np.zeros((2, 4, 3), dtype="u1"))
    bad = tmp_path / f"{SECRET} unknown.npy"
    if failure == "truncated":
        bad.write_bytes(left.read_bytes()[:-1])
    elif failure == "invalid":
        bad.write_text(f"{SECRET}</script><script>not-a-record</script>")
    elif failure == "link":
        bad.symlink_to(left)
    elif failure == "object":
        np.save(bad, np.array([SECRET], dtype=object), allow_pickle=True)
    target = tmp_path / "missing.html"
    agent(tmp_path, "diff", "ERROR", left, bad, "-o", target, error="INPUT_READ")
    assert not target.exists()


@pytest.mark.parametrize("command", ["diff", "compare", "recheck"])
def test_no_verdict_on_conflict_or_real_write_failure(tmp_path, command):
    pair = Pair(tmp_path)
    pair.prepare()
    if command == "diff":
        args = (tmp_path / "r/data/model_input-None.npy", tmp_path / "c/data/model_input-None.npy")
    elif command == "compare":
        args = batch_args(tmp_path)
    else:
        pair.check(0, prepare=False)
        pair.runs["c"]["run_id"] = "fresh"
        pair.prepare()
        args = batch_args(tmp_path, pair.out / "report.json")
    taken = tmp_path / f"{SECRET} existing"
    if command == "diff":
        taken.write_text(SECRET)
        sentinel = taken
    else:
        taken.mkdir()
        sentinel = taken / "report.json"
        sentinel.write_text(SECRET)
    before = set(tmp_path.iterdir())
    new = tmp_path / f"{SECRET} new"
    agent(tmp_path, command, "ERROR", *args, "-o", taken, error="OUTPUT_EXISTS")
    agent(tmp_path, command, "ERROR", *args, "-o", new, error="OUTPUT_WRITE", fail_write=True)
    assert sentinel.read_text() == SECRET and set(tmp_path.iterdir()) == before
    assert not new.exists()
    agent(tmp_path, command, "PASS", *args, "-o", new)
    assert (new if command == "diff" else new / "index.html").stat().st_size > 8192


@pytest.mark.parametrize("command", ["diff", "compare", "recheck"])
def test_parser_conflicts_and_normal_help(tmp_path, command):
    # Include the marker both before and after --agent in raw argv.
    agent(tmp_path, command, "ERROR", "--" + SECRET, error="INVALID_ARGUMENT")
    agent(tmp_path, command, "ERROR", "--json", error="INVALID_ARGUMENT")
    agent(tmp_path, command, "ERROR", "--agent", error="INVALID_ARGUMENT")
    info = invoke(tmp_path, 0, command, "--agent", "--help")
    assert b"--agent" in info.stdout and b"--json" in info.stdout
    assert not info.stdout.lstrip().startswith(b"{")
    version = invoke(tmp_path, 0, command, "--agent", "--version")
    assert version.stdout.startswith(b"pixelaudit") and not version.stderr
    malformed = invoke(tmp_path, 2, command, "--agent=" + SECRET)
    assert parse(malformed.stdout)["error"]["code"] == "INVALID_ARGUMENT"
    assert SECRET.encode() not in malformed.stderr + malformed.stdout
    assert invoke(tmp_path, 0, "--version").stdout.startswith(b"pixelaudit ")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("ending", ["/", "/."])
def test_directory_syntax_cannot_publish_to_a_different_file(tmp_path, ending):
    x = save(tmp_path, "l", np.zeros((2, 4, 3), dtype="u1"))
    original = x.read_bytes()
    output = tmp_path / f"{SECRET}-file"
    # Do not wrap the trailing slash in Path. It must reach the parser unchanged.
    raw = str(output) + ending
    agent(tmp_path, "diff", "ERROR", x, x, "-o", raw, error="INVALID_ARGUMENT")
    assert not output.exists() and set(tmp_path.iterdir()) == {x}
    assert x.read_bytes() == original


def test_mutually_exclusive_and_invalid_values_cannot_commit(tmp_path):
    x = save(tmp_path, "l", np.zeros((2, 4, 3), dtype="u1"))
    target = Path("private.html")
    for opts in [
        ("--json",),
        ("--atol", "NaN"),
        ("--rtol", "inf"),
        ("--atol=-1",),
        ("--layout", SECRET),
        ("--preview", "none", "--preview-budget-mib", "1"),
    ]:
        agent(tmp_path, "diff", "ERROR", x, x, *opts, "-o", target, error="INVALID_ARGUMENT")
        assert not (tmp_path / target).exists()
    early = invoke(tmp_path, 2, "diff", "--agent", x, x, "--json", "-o", target)
    assert json.loads(early.stdout)["error"]["code"] == "INVALID_ARGUMENT"
    assert not (tmp_path / target).exists()
    # A literal operand after -- must not silently change legacy error handling.
    literal = invoke(tmp_path, 2, "diff", "--", x, "--agent")
    assert not literal.stdout
