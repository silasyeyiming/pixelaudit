"""Cross both entry points and recover exact HTML bytes, including the compressed path."""

import numpy as np
import pytest
from test_protocol import Pair

from integration.public.assertions import (
    LEGACY,
    SECRET,
    agent,
    batch_args,
    counts,
    exported,
    full_result,
    invoke,
    parse,
    sha,
    views,
)


def guide(root, code, *answers):
    sent = "".join(f"{answer}\n" for answer in answers)
    p = invoke(root, code, "guide", stdin=sent)
    return (p.stdout + p.stderr).decode()


def fingerprints(root):
    return {p.relative_to(root): sha(p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def legacy_bytes(raw, fixture):
    ver = parse(raw)["engine_version"]
    assert ver != "0.1.0-alpha.3" and raw.count(ver.encode()) == 1
    old = raw.replace(ver.encode(), b"0.1.0-alpha.3")
    assert sha(old) == LEGACY[fixture]
    return old


def test_guide_demo_handoff_and_protocol_compatibility(tmp_path):
    demo = tmp_path / f"{SECRET} demo $(touch EXECUTED)"
    intro = guide(tmp_path, 0, "1", demo, "y")
    assert "合成" in intro and str(demo) in intro
    old_inputs = fingerprints(demo)
    outputs = views(demo / "index.html")
    expected = {
        "A-B-full": ("DIFF", "resized", "DIFF"),
        "A-D-input": ("DIFF", "model_input", "DIFF"),
        "A-C-full": ("PASS", None, "PASS"),
        "A-E-full": ("INCOMPLETE", None, "INCOMPLETE"),
        "A-D-full": ("INCOMPLETE", "model_input", "DIFF"),
    }
    assert len(outputs) == 5
    index = {}
    for view in outputs:
        raw = exported(view)
        doc = parse(raw)
        key = f"A-{doc['cand_id']}-{doc['mode']}"
        assert key not in index and (demo / key / "report.json").read_bytes() == raw
        brief = index[key] = view["agent"]
        assert brief["scope"] == "synthetic" and brief["report_sha256"] == sha(raw)
        assert brief["summary"] == parse((demo / key / "analysis.json").read_bytes())["summary"]
        assert brief["format"] == "pixelaudit.agent/1"
        assert (
            brief["status"],
            doc["cases"][0]["first_diff"],
            doc["cases"][0]["final_input"],
        ) == expected[key]
        assert brief["exit_code"] == doc["exit_code"]
        assert brief["build_bound"] is False
        if brief["cases"]:
            (case,) = brief["cases"]
            assert case["stages"] == doc["cases"][0]["stages"]
            assert (case["first_diff"], case["final_input"]) == expected[key][1:]
    assert index["A-D-full"]["summary"] == counts(1, 0, 1, 1, 1, 1)
    assert index["A-E-full"]["summary"] == counts(1, 0, 1, 0, 0)
    assert index["A-D-input"]["summary"] == counts(1, 0, 0, 1, 1)

    e = demo / "evidence"
    left, right = [e / side / "data/model_input.npy" for side in ("A", "B")]
    a, b = [np.load(path, allow_pickle=False) for path in (left, right)]
    mask = (a != b).any(axis=1)[0]
    assert mask.sum() == 640 and mask[499].all() and (a != b).sum() == 1920
    short = agent(tmp_path, "diff", "DIFF", left, right, "-o", "quick.html")
    assert short["scope"] == "arrays" and short["first_at_xyc"] == [0, 499, 0]
    assert short["metrics"]["different_pixels"] == 640
    assert short["metrics"]["max_at_xyc"] == [320, 499, 0]
    # The one-row anomaly extends to the right edge. Its far corner is exclusive.
    band = {
        "bbox_xyxy": [0, 499, 640, 500],
        "different_pixels": 640,
        "different_elements": 1920,
        "max_abs": 0.52156862616539,
        "max_at_xyc": [320, 499, 0],
    }
    focus = dict(first_at_xyc=[0, 499, 0], region_count=1, peak_region=band)
    assert short["focus"] == focus
    assert index["A-B-full"]["cases"][0]["focus"] == {
        "model_input": focus,
        "letterbox": dict(focus, peak_region=dict(band, max_abs=133, max_at_xyc=[320, 499, 2])),
    }
    assert "取整" not in str(short) and "first_diff" not in short
    legacy = invoke(tmp_path, 1, "diff", left, right, "--json").stdout
    legacy_bytes(legacy, "diff")
    human = tmp_path / "guide quick.html"
    intro = guide(tmp_path, 1, "2", left, right, human, "y")
    assert "atol=0" in intro and "rtol=0" in intro and "歧义" not in intro
    for path in (tmp_path / "quick.html", human):
        (view,) = views(path)
        assert exported(view) == legacy and view["agent"] == short

    base = ["--suite", e / "suite.json", "--policy", e / "full.json", "--ref", e / "A", "--cand"]
    before = tmp_path / "before"
    prev = before / "report.json"
    after = tmp_path / "after"
    for op, args, rc, out, status, known, fixture, key in [
        (
            "compare",
            [*base, e / "B"],
            1,
            before,
            "DIFF",
            counts(1, 0, 0, 1, 1),
            "before",
            "A-B-full",
        ),
        (
            "recheck",
            ["--previous", prev, *base, e / "C"],
            0,
            after,
            "PASS",
            counts(1, 1, 0, 0, 0),
            "after",
            "A-C-full",
        ),
    ]:
        brief = agent(tmp_path, op, status, *args, "-o", out)
        full_result(out, brief, known)
        assert brief == index[key]
        original = invoke(tmp_path, rc, op, *args, "--json", "-o", f"old-cli-{fixture}")
        assert original.stdout == (out / "report.json").read_bytes()
        old = legacy_bytes(original.stdout, fixture)
        analysis = (out / "analysis.json").read_bytes()
        # Only the embedded digest of the versioned report may change.
        assert (
            sha(analysis.replace(sha(original.stdout).encode(), LEGACY[fixture].encode()))
            == LEGACY[fixture + "-analysis"]
        )
        if op == "compare":
            historical = tmp_path / "alpha3.json"
            historical.write_bytes(old)
            (case,) = brief["cases"]
            assert (case["first_diff"], case["last_match_before"]) == ("resized", "decoded")
            assert case["ref_geometry"]["resized_wh"] == [640, 360]
            assert case["cand_geometry"]["resized_wh"] == [640, 359]
            assert case["stages"]["model_input"]["metrics"] == short["metrics"]
        else:
            assert brief["changes"] == dict(
                resolved=1, persistent=0, new=0, unchanged=0, unverified=0
            )
            change = (out / "changes.json").read_bytes()
            for k, path in (("before", prev), ("after", out / "report.json")):
                assert change.count(sha(path.read_bytes()).encode()) == 1
                change = change.replace(sha(path.read_bytes()).encode(), LEGACY[k].encode())
            assert sha(change) == LEGACY["changes"]
    human = tmp_path / "guide full"
    intro = guide(tmp_path, 1, "3", e / "suite.json", e / "full.json", e / "A", e / "B", human, "y")
    assert all(
        str(token) in intro
        for token in (e / "A", e / "B", "full", human, "0.000001", "rtol=0", "合成")
    )
    full_result(human, index["A-B-full"], counts(1, 0, 0, 1, 1))
    assert (human / "report.json").read_bytes() == prev.read_bytes()
    agent(
        tmp_path,
        "recheck",
        "ERROR",
        "--previous",
        historical,
        *base,
        e / "C",
        "-o",
        "invalid",
        error="BASELINE_CHANGED",
    )
    assert fingerprints(demo) == old_inputs
    assert not (tmp_path / "invalid").exists() and not (tmp_path / "EXECUTED").exists()


@pytest.mark.parametrize("answer", ["q", "n", "", "EOF"])
def test_no_approval_no_output(tmp_path, answer):
    pair = Pair(tmp_path)
    pair.prepare()
    a, b = (tmp_path / side / "data/model_input-None.npy" for side in ("r", "c"))
    args = batch_args(tmp_path)
    answer = [] if answer == "EOF" else [answer]
    inputs = fingerprints(tmp_path)
    for choice in [["1"], ["2", a, b], ["3", *args[1::2]]]:
        output = tmp_path / "cancelled"
        text = guide(tmp_path, 0, *choice, output, *answer)
        assert all(k in text for k in ("取消", "范围", "容差", "输出", str(output)))
        assert not output.exists() and fingerprints(tmp_path) == inputs
    assert "取消" in guide(tmp_path, 0)
    assert "取消" in guide(tmp_path, 0, "2", a)
    assert "取消" in guide(tmp_path, 0, "3", args[1])
    assert not list(tmp_path.glob(".pixelaudit-*"))


@pytest.mark.parametrize("ending", ["/", "/."])
def test_guide_retries_directory_syntax_before_approval(tmp_path, ending):
    source = tmp_path / "source.npy"
    np.save(source, np.zeros((2, 4, 3), dtype="u1"))
    original = source.read_bytes()
    invalid = tmp_path / "directory"
    final = tmp_path / "explicit.html"
    guide(tmp_path, 0, "2", source, source, str(invalid) + ending, final, "y")
    assert not invalid.exists() and set(tmp_path.iterdir()) == {source, final}
    assert source.read_bytes() == original
    (view,) = views(final)
    assert view["agent"]["status"] == "PASS"


def test_guide_ambiguous_layout_retry_and_literal_paths(tmp_path):
    a = tmp_path / "费用 $HOME $(touch EXECUTED).npy"
    b = tmp_path / "input & candidate.npy"
    np.save(a, np.zeros((1, 3, 4, 3), dtype="<f4"))
    np.save(b, np.zeros((1, 3, 4, 3), dtype="<f4"))
    occupied = tmp_path / "occupied.html"
    occupied.write_text(SECRET)
    output = tmp_path / "out ; touch EXECUTED"
    txt = guide(
        tmp_path,
        1,
        "?",
        2,
        "not here",
        f'"{a}"',
        b,
        occupied,
        output,
        "invalid",
        "NCHW",
        "nhwc",
        "y",
    )
    assert all(str(s) in txt for s in (a, b, output, "参考", "候选", "NCHW", "NHWC", "歧义"))
    assert occupied.read_text() == SECRET and not (tmp_path / "EXECUTED").exists()
    expected = agent(
        tmp_path, "diff", "DIFF", a, b, "--ref-layout", "nchw", "--cand-layout", "nhwc"
    )
    (view,) = views(output)
    assert view["agent"] == expected and expected["codes"] == ["ABI"]
    unique = tmp_path / "definite.npy"
    np.save(unique, np.zeros((1, 3, 4, 5), dtype="<f4"))
    txt = guide(tmp_path, 1, 2, unique, b, "one.html", "nhwc", "y")
    assert txt.count("歧义") == 1
    (view,) = views(tmp_path / "one.html")
    assert (view["agent"]["ref_layout"], view["agent"]["cand_layout"]) == ("NCHW", "NHWC")


def test_source_only_never_starts_a_project(tmp_path):
    script = tmp_path / "build.sh"
    script.write_text("#!/bin/sh\ntouch EXECUTED\n")
    script.chmod(0o700)
    (tmp_path / "reference.py").write_text('open("EXECUTED","w").close()')
    old = fingerprints(tmp_path)
    text = guide(tmp_path, 0, 4, script, "y")
    assert all(
        word in text
        for word in ("Python", "C++", "examples/reference.py", "examples/candidate.cpp")
    )
    assert fingerprints(tmp_path) == old


def test_guided_incomplete_is_not_success_or_a_cancel(tmp_path):
    p = Pair(tmp_path)
    del p.item()["stages"]["decoded"]
    p.put("c", "model_input", p.tensor(0.25))
    p.prepare()
    args = batch_args(tmp_path)
    protected = tmp_path / "c/forbidden"
    path = tmp_path / "正式复核"
    txt = guide(tmp_path, 2, "3", *args[1::2], protected, path, "y")
    assert "INCOMPLETE" in txt and not protected.exists()
    brief = agent(tmp_path, "compare", "INCOMPLETE", *args, "-o", "same")
    full_result(path, brief, counts(1, 0, 1, 1, 1, 1))
    assert (path / "report.json").read_bytes() == (tmp_path / "same/report.json").read_bytes()
