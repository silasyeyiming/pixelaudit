"""Protocol 1 guards for offline histories and externally supplied policy budgets."""

import shutil

import pytest
from PIL import Image
from test_live import LOCAL, ci, prepare, producer, script
from test_protocol import Pair, invoke, load, sha, write


@pytest.mark.parametrize(
    "name", ["ci-live-", "ci-live-local", "ci-live-" + "a" * 55, "ci-live-" + "A" * 56]
)
def test_ordinary_ci_prefix_is_not_a_build(tmp_path, name):
    pair = Pair(tmp_path)
    pair.runs["c"]["run_id"] = name
    pair.put("c", "model_input", pair.tensor(1))
    pair.check(1, env=LOCAL)
    old = pair.out / "report.json"
    if name == "ci-live-local":
        write(pair.out / "build.json", {"unrelated": True})
    pair.runs["c"]["run_id"] = "new"
    pair.put("c", "model_input", pair.tensor())
    pair.check(0, old=old, env=LOCAL)
    assert pair.changes["cases"][0]["change"] == "resolved"


@pytest.fixture
def live_reference(tmp_path):
    images = prepare(tmp_path)
    good = producer(tmp_path, "good")
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        images,
        "--program",
        good,
        "-o",
        "ref",
        cwd=tmp_path,
        env=LOCAL,
    )
    return good


def test_live_history_cannot_be_downgraded(tmp_path, live_reference):
    ci(tmp_path, 1, producer(tmp_path, "bad", "x[:,::-1]"), "old")
    old = tmp_path / "old/report.json"
    shutil.copytree(tmp_path / "ref", tmp_path / "repacked")
    run = tmp_path / "repacked/run.json"
    write(run, dict(load(run), run_id="offline"))

    # Preserve the real report in one copy, the build and candidate digest in another.
    detached = tmp_path / "detached.json"
    shutil.copyfile(old, detached)
    renamed = tmp_path / "old/renamed.json"
    write(renamed, dict(load(old), cand_id="ordinary-label"))
    for previous in (old, detached, renamed):
        proc = invoke(
            2,
            "recheck",
            "--previous",
            previous,
            "--suite",
            "spec/suite.json",
            "--policy",
            "spec/full.json",
            "--ref",
            "ref",
            "--cand",
            "repacked",
            "--json",
            "-o",
            "downgrade",
            cwd=tmp_path,
            env=LOCAL,
        )
        assert b"BASELINE_CHANGED" in proc.stderr and not proc.stdout
        assert not (tmp_path / "downgrade").exists()
    ci(tmp_path, 0, live_reference, "fresh", prev="old")


def test_unrelated_live_build_next_to_ordinary_report(tmp_path, live_reference):
    ci(tmp_path, 0, live_reference, "other")
    pair = Pair(tmp_path)
    pair.runs["c"]["run_id"] = "ci-live-lab"
    pair.check(0, env=LOCAL)
    old = pair.out / "report.json"
    shutil.copyfile(tmp_path / "other/build.json", pair.out / "build.json")
    pair.runs["c"]["run_id"] = "another"
    pair.check(0, old=old, env=LOCAL)


def test_synthetic_history_is_never_a_live_build(tmp_path):
    pair = Pair(tmp_path)
    pair.suite["kind"] = "synthetic"
    for side in pair.runs.values():
        side["producer"]["kind"] = "synthetic"
    pair.runs["c"]["run_id"] = "ci-live-" + "a" * 56
    pair.check(0, env=LOCAL)
    old = pair.out / "report.json"
    pair.runs["c"]["run_id"] = "new"
    pair.check(0, old=old, env=LOCAL)


def test_recheck_rejects_impossible_policy_before_history(tmp_path):
    pair = Pair(tmp_path)
    pair.check(0, env=LOCAL)
    old = pair.out / "report.json"
    pair.runs["c"]["run_id"] = "new"
    pair.policy["target_wh"] = (8192, 8192)
    assert b"LIMIT" in pair.check(2, old=old, invalid=True, env=LOCAL)


@pytest.mark.parametrize("damage", ["missing", "forged", "truncated"])
def test_compact_header_exception_needs_real_arrays(tmp_path, damage):
    pair = Pair(tmp_path)
    pair.policy.update(mode="input", target_wh=(7711, 2901))
    for side in ("r", "c"):
        item = pair.item(side)["stages"]["model_input"]
        item["shape"] = [1, 3, 2901, 7711]
        path = tmp_path / side / item["file"]
        if damage == "missing":
            path.unlink()
        if damage == "truncated":
            # A valid compact header alone cannot attest to the missing data.
            text = b"{'descr':'<f4','fortran_order':False,'shape':(1,3,2901,7711),}"
            raw = b"\x93NUMPY\x01\x00\x66\x00" + text.ljust(101) + b"\n"
            assert len(raw) == 112
            path.write_bytes(raw)
            item["sha256"] = sha(raw)
    assert b"LIMIT" in pair.check(2, invalid=True, env=LOCAL)


@pytest.mark.parametrize("command", ["compare", "ci"])
@pytest.mark.parametrize(
    "mode,target,n,last,over",
    [
        # Last admissible FP32 pixel count and the next one, including the v1 header.
        ("input", (6337, 3530), 1, 15, False),
        ("input", (7711, 2901), 1, 15, True),
        # The payload alone fits in 16 GiB, but 65 headers put it over.
        ("input", (3264, 6748), 65, 15, True),
        # Full evidence requires 16 GiB - 1 and 16 GiB + 2 bytes respectively.
        # Neither the optional resized array nor decoded pixels in input mode are mandatory.
        ("full", (2950, 5973), 65, 31, False),
        ("full", (2950, 5973), 65, 32, True),
        ("input", (2950, 5973), 65, 32, False),
    ],
)
def test_manual_policy_preflight(tmp_path, command, mode, target, n, last, over):
    # Small, real PNGs and small recorded arrays. For a feasible target, compare
    # must still diagnose shape mismatches rather than reject on estimated capacity.
    pair = Pair(tmp_path, tuple(f"sample-{i:02}" for i in range(n)), size=(15, 1))
    pair.policy.update(mode=mode, target_wh=target)
    images = tmp_path / "pictures"
    images.mkdir()
    for i, case in enumerate(pair.suite["cases"]):
        dims = (last if i == n - 1 else 15, 1)
        path = images / f"{i}.png"
        Image.new("RGB", dims).save(path)
        digest = sha(path.read_bytes())
        case.update(wh=dims, source_sha256=digest)
        for side in ("r", "c"):
            pair.item(side, i)["source_sha256"] = digest
    pair.prepare()
    if command == "compare":
        if over:
            assert b"LIMIT" in pair.check(2, invalid=True, prepare=False, env=LOCAL)
        else:
            cases = pair.check(1, prepare=False, env=LOCAL)
            assert all("SHAPE" in c["stages"]["model_input"]["codes"] for c in cases)
    else:
        program = script(tmp_path, "mark", "touch started")
        proc = invoke(
            2,
            "ci",
            "--suite",
            "suite.json",
            "--policy",
            "policy.json",
            "--ref",
            "r",
            "--images",
            images,
            "--program",
            program,
            "--program-sha256",
            sha(program.read_bytes()),
            "--revision",
            "1" * 40,
            "--job-id",
            "test",
            "--json",
            "-o",
            "out",
            cwd=tmp_path,
            env=LOCAL,
        )
        assert (tmp_path / "started").exists() == (not over)
        assert (b"LIMIT" if over else b"MISSING") in proc.stderr
        assert not proc.stdout and not (tmp_path / "out").exists()
