"""Pair compares the requested stages and validates every file actually supplied."""

import json

import pytest
from test_live import LOCAL, prepare, producer
from test_protocol import invoke, load, sha, validate

OPT = ("--capture-scope", "input")


def probe(root, code=0, *options, env=LOCAL):
    result = invoke(
        code,
        "preflight",
        "pair",
        "--images",
        "pictures",
        "--width",
        5,
        "--height",
        4,
        *options,
        "--answer=3",
        cwd=root,
        env=env,
    )
    assert not result.stderr
    doc = json.loads(result.stdout)
    validate("answer-v3", doc)
    return doc


def pair(root, ref, cand, *options, out="audit", code=0, env=LOCAL):
    result = invoke(
        code,
        "pair",
        "--images",
        "pictures",
        "--width",
        5,
        "--height",
        4,
        "--ref-program",
        ref,
        "--cand-program",
        cand,
        "-o",
        out,
        *options,
        "--answer=3",
        cwd=root,
        env=env,
    )
    assert not result.stderr
    return json.loads(result.stdout)


def test_pair_space_planned_without_writes(tmp_path):
    images = prepare(tmp_path)
    original = next(images.iterdir()).stat().st_size
    out = tmp_path / "私有 路径"
    d = probe(tmp_path, 0, *OPT, "-o", out)["detail"]
    assert d["capture_scope"] == "input" and d["mode"] == "input"
    space = d["space"]
    assert space["required_npy_per_side"] == 368 and space["required_npy_both"] == 736
    assert space["required_files_per_side"] == 1 and space["required_files_both"] == 2
    assert space["temporary_bytes"] == original + 368
    assert space["full_with_canvas_sized_resize_npy_both"] == (368 + 3 * 188) * 2
    assert space["quota_bytes"] is None
    assert space["output_available_bytes"] > 0 and space["temporary_available_bytes"] > 0
    assert not out.exists() and "私有" not in str(d)
    full = probe(tmp_path, 0, "--full")["detail"]
    assert full["capture_scope"] is None
    assert full["space"]["required_npy_per_side"] == 368 + 2 * 188
    assert full["space"]["temporary_bytes"] == original + 368 + 2 * 188
    assert full["space"]["output_available_bytes"] is None


def test_input_request_targeted_before_writes(tmp_path):
    prepare(tmp_path)
    program = producer(tmp_path, "双 端")
    docs = {}
    for name, options, count in (("request", OPT, 2), ("default", (), 8), ("full", ("--full",), 8)):
        out = tmp_path / name
        doc = pair(
            tmp_path,
            program,
            program,
            *options,
            out=name,
            env={**LOCAL, "PIXELAUDIT_CAPTURE_SCOPE": "input"},
        )
        assert doc["status"] == "PASS"
        assert len(list(out.rglob("*.npy"))) == count
        docs[name] = load(out / "capture-scope.json")
        assert docs[name]["capture_scope"] == ("input" if name == "request" else None)
        assert docs[name]["mode"] == doc["mode"]
        for side in ("ref", "cand"):
            received = docs[name][side]
            assert received["run_sha256"] == sha((out / side / "run.json").read_bytes())
            assert received["npy_files"] == count // 2
            assert received["npy_bytes"] == sum(
                f.stat().st_size for f in (out / side).rglob("*.npy")
            )
            stored = [f for f in (out / side).rglob("*") if f.is_file()]
            assert received["stored_bytes"] == sum(f.stat().st_size for f in stored)
            assert received["stored_files"] == len(stored)
            assert received["temporary_files"] == (3 if count == 2 else 7)
            assert received["cases"][0]["missing_required"] == []
            assert received["cases"][0]["sample"] == 1
    assert docs["request"]["ref"]["cases"][0]["received"] == ["model_input"]
    assert docs["request"]["ref"]["cases"][0]["geometry"] is False
    for side in ("ref", "cand"):
        assert (
            len({next((tmp_path / k / side).rglob("*model_input.npy")).read_bytes() for k in docs})
            == 1
        )


@pytest.mark.parametrize("option", [("--full", *OPT), ("--capture-scope", "私有")])
def test_scope_never_silently_downgrades(tmp_path, option):
    prepare(tmp_path)
    program = producer(tmp_path, "私有")
    for doc in [probe(tmp_path, 2, *option), pair(tmp_path, program, program, *option, code=2)]:
        assert doc["status"] == "ERROR" and doc["error"]["reason"] == "INVALID_ARGUMENT"
        assert "私有" not in str(doc)
    assert not (tmp_path / "audit").exists()


def legacy(root, suffix=""):
    p = producer(root, "legacy")
    p.write_text(
        p.read_text().replace(
            "job=Live()", "import os\nos.environ.pop('PIXELAUDIT_CAPTURE_SCOPE',None)\njob=Live()"
        )
        + suffix
    )
    return p


def test_legacy_extra_members_reported_without_widening(tmp_path):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    old = legacy(tmp_path)
    doc = pair(tmp_path, old, modern, *OPT)
    assert doc["status"] == "PASS" and doc["mode"] == "input"
    assert doc["comparable"] == {"decoded": 0, "letterbox": 0, "resized": 0, "model_input": 1}
    inv = load(tmp_path / "audit/capture-scope.json")
    assert inv["capture_scope"] == "input"
    assert inv["ref"]["npy_files"] == 4 and inv["cand"]["npy_files"] == 1
    assert inv["ref"]["cases_with_extra_exports"] == 1
    assert inv["cand"]["cases_with_extra_exports"] == 0
    assert inv["ref"]["cases"][0]["geometry"] is True
    assert inv["ref"]["cases"][0]["received"] == ["decoded", "resized", "letterbox", "model_input"]
    assert inv["ref"]["temporary_bytes"] > inv["cand"]["temporary_bytes"]


@pytest.mark.parametrize("member", ["decoded.npy", "resized.npy", "letterbox.npy", "geometry.json"])
def test_receipt_still_covers_ignored_exports(tmp_path, member):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    old = legacy(
        tmp_path,
        f"""
from pathlib import Path
item=next(Path(os.environ['PIXELAUDIT_OUTPUT']).glob('*.{member}'))
raw=item.read_bytes()
if item.suffix=='.json':
    item.write_bytes(raw+b' ')
else:
    item.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
""",
    )
    doc = pair(tmp_path, modern, old, *OPT, code=2)
    assert doc["status"] == "ERROR"
    assert doc["error"]["code"] == "HASH" and doc["error"]["side"] == "cand"
    assert not (tmp_path / "audit").exists() and not list(tmp_path.glob(".pixelaudit-*"))


def test_unavailable_full_stages_never_become_input_pass(tmp_path):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    sparse = producer(tmp_path, "tensor only")
    sparse.write_text(sparse.read_text().replace("job=Live()", "job=Live()\njob.input_only=True"))
    doc = pair(tmp_path, modern, sparse, "--full", code=2)
    assert doc["status"] == "INCOMPLETE" and doc["mode"] == "full"
    actual = load(tmp_path / "audit/capture-scope.json")
    assert actual["mode"] == "full" and actual["capture_scope"] is None
    assert actual["cand"]["cases"][0]["received"] == ["model_input"]
    assert actual["cand"]["cases"][0]["missing_required"] == ["decoded", "letterbox", "geometry"]


def test_missing_tensor_cannot_publish(tmp_path):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    incomplete = producer(tmp_path, "empty")
    incomplete.write_text(incomplete.read_text().replace("job.tensor(x)", "pass"))
    doc = pair(tmp_path, modern, incomplete, *OPT, code=2)
    assert doc["status"] == "ERROR" and doc["error"]["side"] == "cand"
    assert doc["error"]["code"] == "MISSING"
    assert not (tmp_path / "audit").exists() and not list(tmp_path.glob(".pixelaudit-*"))


def test_standalone_capture_does_not_inherit_pair_selection(tmp_path):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    invoke(
        0,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        "pictures",
        "--program",
        modern,
        "-o",
        "ref",
        cwd=tmp_path,
        env={**LOCAL, "PIXELAUDIT_CAPTURE_SCOPE": "input"},
    )
    assert len(list((tmp_path / "ref").rglob("*.npy"))) == 4


def test_quick_read_of_existing_npy_keeps_capture_untouched(tmp_path):
    prepare(tmp_path)
    modern = producer(tmp_path, "new")
    pair(tmp_path, modern, modern, *OPT)
    files = sorted((tmp_path / "audit").rglob("*.npy"))
    assert len(files) == 2
    before = [sha(p.read_bytes()) for p in files]
    result = invoke(0, "diff", *files, "--answer=3", cwd=tmp_path, env=LOCAL)
    answer = json.loads(result.stdout)
    assert answer["numeric"]["relation"] == "EQUAL"
    assert [sha(p.read_bytes()) for p in files] == before


@pytest.mark.parametrize("fault", ["program", "temporary", "existing", "under_images"])
def test_known_permission_and_destination_errors_do_not_launch(tmp_path, fault):
    from test_live import script

    prepare(tmp_path)
    ref = script(tmp_path, "ref", "touch invoked")
    cand = script(tmp_path, "cand", "touch invoked")
    env = LOCAL.copy()
    out = "audit"
    if fault == "program":
        cand.chmod(0o600)
    if fault == "temporary":
        env["TMPDIR"] = str(cand)
    if fault == "existing":
        (tmp_path / out).mkdir()
    if fault == "under_images":
        out = "pictures/audit"
    doc = pair(tmp_path, ref, cand, *OPT, code=2, env=env, out=out)
    assert doc["status"] == "ERROR"
    if fault == "temporary":
        assert doc["error"]["object"] == "TMPDIR"
    assert not (tmp_path / "invoked").exists() and not list(tmp_path.glob(".pixelaudit-*"))
    if fault == "existing":
        assert not list((tmp_path / out).iterdir())
    else:
        assert not (tmp_path / out).exists()


def test_readonly_foreign_execute_bit_is_insufficient(tmp_path):
    import os

    from test_live import script

    prepare(tmp_path)
    ref = script(tmp_path, "ref", "touch invoked")
    cand = script(tmp_path, "cand", "touch invoked")
    cand.chmod(0o601)
    # Some privileged executors have a genuine override. Keep the negative
    # deterministic there by removing all execute bits for that invocation.
    if os.access(cand, os.X_OK):
        cand.chmod(0o600)
    doc = probe(tmp_path, 2, *OPT, "--ref-program", ref, "--cand-program", cand)
    assert doc["error"]["object"] == "--cand-program"
    doc = pair(tmp_path, ref, cand, *OPT, code=2)
    assert doc["status"] == "ERROR" and doc["error"]["object"] == "--cand-program"
    assert not (tmp_path / "invoked").exists() and not (tmp_path / "audit").exists()


def test_summary_does_not_echo_child_output_or_identity(tmp_path):
    prepare(tmp_path)
    canary = "capture-site-sensitive"
    modern = producer(tmp_path, canary)
    modern.write_text(modern.read_text() + f"print({canary!r},file=sys.stderr)\n")
    common = [
        "pair",
        "--images",
        "pictures",
        "--width",
        5,
        "--height",
        4,
        "--ref-program",
        modern,
        "--cand-program",
        modern,
        *OPT,
        "--summary",
    ]
    result = invoke(0, *common, "-o", "audit", cwd=tmp_path, env=LOCAL)
    doc = json.loads(result.stdout)
    assert doc["format"] == "pixelaudit.summary/1" and doc["status"] == "PASS"
    assert canary.encode() not in result.stdout and not result.stderr
    assert doc["review_sha256"] == sha((tmp_path / "audit/report/review.json").read_bytes())
    assert len(list((tmp_path / "audit").rglob("*.npy"))) == 2
    result = invoke(2, *common, "--answer=3", "-o", "second", cwd=tmp_path, env=LOCAL)
    assert not result.stderr and canary.encode() not in result.stdout
    assert json.loads(result.stdout)["status"] == "ERROR"
    assert not (tmp_path / "second").exists()


@pytest.mark.parametrize("indirect", [False, True])
def test_pair_never_places_temporary_files_under_images(tmp_path, indirect):
    from test_live import script

    images = prepare(tmp_path)
    if indirect:
        directory = tmp_path / "indirect"
        directory.symlink_to(images, target_is_directory=True)
    else:
        directory = images
    env = {**LOCAL, "TMPDIR": str(directory)}
    marker = script(tmp_path, "marker", "touch invoked")
    for doc in (
        probe(tmp_path, 2, *OPT, env=env),
        pair(tmp_path, marker, marker, *OPT, env=env, code=2),
    ):
        assert doc["status"] == "ERROR" and doc["error"]["object"] == "TMPDIR"
        assert doc["error"]["code"] == "UNSAFE_PATH"
    assert not (tmp_path / "invoked").exists()
    assert not (tmp_path / "audit").exists() and not list(images.glob("pa-live-*"))


def test_one_thousand_case_limit_applies_to_input_exports(tmp_path):
    images = prepare(tmp_path)
    data = next(images.iterdir()).read_bytes()
    for i in range(999):
        (images / f"{i}.png").write_bytes(data)
    doc = probe(tmp_path, 0, *OPT)
    assert doc["detail"]["capacity"]["cases"] == 1000
    assert doc["detail"]["space"]["required_files_both"] == 2000
    (images / "extra.png").write_bytes(data)
    assert probe(tmp_path, 2, *OPT)["error"]["code"] == "LIMIT"


@pytest.mark.parametrize("scope", ["default", "input"])
def test_cpp_image_errors_keep_their_identity_when_exports_are_suppressed(tmp_path, scope):
    import os
    import subprocess

    from test_protocol import ROOT

    source = tmp_path / "stage.cpp"
    source.write_text(r"""
#include <pixelaudit.hpp>
#include <iostream>
#include <stdexcept>

int main() {
    const pixelaudit::Live job;
    const std::uint8_t rgb[3]{};
    for (const char *name : {"invalid", "model_input"}) {
        try {
            job.image(name, rgb, 1, 1, 3, 3);
            return 3;
        } catch (const std::runtime_error &error) {
            std::cout << error.what() << '\n';
        }
    }
}
""")
    entry = tmp_path / "check"
    subprocess.run(
        [
            os.getenv("CXX", "c++"),
            "-std=c++17",
            "-Werror",
            "-I",
            ROOT / "adapters/cpp",
            source,
            "-o",
            entry,
        ],
        check=True,
        timeout=45,
    )
    folder = tmp_path / "out"
    folder.mkdir()
    env = dict(
        os.environ,
        PIXELAUDIT_INPUT="generated",
        PIXELAUDIT_CASE="sample",
        PIXELAUDIT_OUTPUT=str(folder),
        PIXELAUDIT_CHALLENGE="a1" * 32,
    )
    env.pop("PIXELAUDIT_CAPTURE_SCOPE", None)
    if scope == "input":
        env["PIXELAUDIT_CAPTURE_SCOPE"] = scope
    p = subprocess.run([entry], env=env, capture_output=True, check=True, timeout=10)
    assert p.stdout == b"unknown snapshot\nuse tensor() for model input\n" and not p.stderr
    assert list(folder.iterdir()) == []
