"""Readiness has no gate authority. No code launch, value conversion or file writes."""

import json
import shlex
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_live import LOCAL, prepare, script
from test_protocol import invoke, load, sha, validate
from v6_boundaries import FILES, fixture


def tree(root):
    return {
        str(p.relative_to(root)): sha(p.read_bytes()) if p.is_file() else None
        for p in root.rglob("*")
    }


def probe(root, code, *args):
    before = tree(root)
    p = invoke(code, "preflight", *args, "--answer=3", cwd=root, env=LOCAL)
    assert not p.stderr and len(p.stdout.splitlines()) == 1
    assert not any(
        key.encode() in p.stdout for key in (str(root), "secret name", "item-0001", "私有")
    )
    assert tree(root) == before
    v = json.loads(p.stdout)
    validate("answer-v3", v)
    assert v["command"] == "preflight" and v["exit_code"] == code and v["redacted"]
    assert v["status"] not in {"PASS", "DIFF", "INCOMPLETE"}
    if v["status"] == "ERROR":
        assert code == 2 and v["error"]["can_continue"] is False and v["decision"] == "HOLD"
        return v
    assert v["formal_verdict"] is False and v["programs_executed"] is False
    assert v["detail"]["ready"] is (code == 0)
    assert v["status"] == ("SUPPORTED" if code == 0 else "NEEDS_ATTENTION")
    assert v["next_step"] and v["fallback"] and v["operation_status"] == "OK"
    return v


def test_capabilities_available_before_any_files(tmp_path):
    matrix = probe(tmp_path, 0)
    for token in ("<f4", "|u1", "PNG", "[0,1]", "负值", "JPEG", "FP16"):
        assert token in json.dumps(matrix, ensure_ascii=False)
    human = invoke(0, "preflight", cwd=tmp_path)
    assert "不作正式判定" in human.stdout.decode()


@pytest.mark.parametrize(
    ("dtype", "shape", "order", "reason"),
    [
        ("<f4", (1, 3, 4, 5), "C", None),
        ("|u1", (4, 5, 3), "C", None),
        ("<f4", (1, 4, 5, 3), "C", None),
        (">f2", (1, 3, 4, 5), "C", "UNSUPPORTED_FORMAT"),
        (">f4", (1, 3, 4, 5), "C", "UNSUPPORTED_FORMAT"),
        ("<f8", (4, 5, 3), "C", "UNSUPPORTED_FORMAT"),
        ("<f4", (4, 5, 3), "F", "UNSUPPORTED_FORMAT"),
        ("<f4", (1, 3, 5, 3), "C", "LAYOUT_AMBIGUOUS"),
        ("<f4", (5, 5, 4), "C", "UNSUPPORTED_LAYOUT"),
        ("<f4", (2, 3, 5, 4), "C", "UNSUPPORTED_LAYOUT"),
    ],
)
def test_preserves_raw_dtype_hash_and_cautions(tmp_path, dtype, shape, order, reason):
    path = tmp_path / "-私有 数组.npy"
    arr = np.full(shape, 16 if dtype == "|u1" else -0.5, dtype=dtype, order=order)
    np.save(path, arr)
    rel = f"./{path.name}"
    p = probe(tmp_path, 2 if reason else 0, "diff", rel, rel)["detail"]
    for key in ("ref", "cand"):
        assert p[key]["sha256"] == sha(path.read_bytes())
        assert p[key]["dtype"] == dtype and p[key]["bytes"] == path.stat().st_size
        assert p[key]["reason"] == reason
    if reason == "LAYOUT_AMBIGUOUS":
        explicit = probe(tmp_path, 0, "diff", rel, rel, "--layout", "nhwc")
        assert explicit["detail"]["ref"]["layout"] == "NHWC"
        conflict = probe(
            tmp_path, 2, "diff", rel, rel, "--ref-layout", "nchw", "--cand-layout", "nhwc"
        )
        assert conflict["detail"]["ready"] is False
    if reason is None:
        diff = invoke(0, "diff", rel, rel, "--answer=3", cwd=tmp_path)
        report = json.loads(diff.stdout)
        assert report["ref"]["dtype"] == dtype and report["numeric"]["relation"] == "EQUAL"
        assert report["ref"]["sha256"] == p["ref"]["sha256"]


def test_malformed_header_is_never_treated_as_code_or_text(tmp_path):
    path = tmp_path / "a.npy"
    np.save(path, np.zeros((1, 3, 4, 5), dtype="<f4"))
    original = path.read_bytes()
    for content in (b"", original[:-1], original + b"x", original.replace(b"<f4", b"XYZ")):
        path.write_bytes(content)
        v = probe(tmp_path, 2, "diff", path, path)
        assert v["detail"]["ref"]["sha256"] == sha(content)
        assert "XYZ" not in json.dumps(v)
    missing = probe(tmp_path, 2, "diff", "私有", path)
    assert missing["error"]["reason"] == "INPUT_MISSING"
    assert missing["error"]["object"] == "ref"


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("R1", ("RANGE", "RANGE")),
        ("R2", (None, None)),
        ("R3", (None, None)),
        ("R3_required", ("MISSING", None)),
        ("R5", (None, None)),  # independently valid inputs, no cross-side verdict here
        ("N3_source", (None, "SOURCE_MISMATCH")),
        ("N4_nonfinite", (None, "NONFINITE")),
        ("N5_shape", (None, "SHAPE")),
    ],
)
def test_checks_each_side_prior_to_measurement(tmp_path, case, expected):
    fixture(tmp_path, [case])
    v = probe(tmp_path, 2 if any(expected) else 0, "compare", *FILES, "--originals", "originals")
    d = v["detail"]
    for side, folder, code in zip(("ref", "cand"), ("r", "c"), expected, strict=True):
        a = d[side]
        assert a["run_sha256"] == sha((tmp_path / folder / "run.json").read_bytes())
        assert a["verified"] == a["declared"] == sum(a["dtypes"].values())
        if code:
            assert any(f["code"] == code and f["sample"] == 1 for f in a["findings"])
        else:
            assert a["finding_count"] == 0
    if case == "R1":
        assert all(d[s]["findings"][0]["declared_dtype"] == "<f4" for s in ("ref", "cand"))
        assert "diff" in v["fallback"]
    if case == "R5":
        current = invoke(1, "compare", *FILES, "-o", "audit", "--answer=3", cwd=tmp_path, env=LOCAL)
        assert json.loads(current.stdout)["status"] == "DIFF"


def test_standard_batch_checks_only_named_material_and_handles_hash_failure(tmp_path):
    p = fixture(tmp_path, ["N1_pass"])
    name = p.item()["stages"]["model_input"]["file"]
    (tmp_path / "r").rename(tmp_path / "reference")
    (tmp_path / "c").rename(tmp_path / "candidate")
    probe(tmp_path, 0, "compare", "--batch", ".")
    a = tmp_path / "candidate" / name
    raw = a.read_bytes()
    a.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    doc = probe(tmp_path, 2, "compare", "--batch", ".")
    problem = doc["detail"]["cand"]["findings"][0]
    assert problem["code"] == "HASH" and problem["declared_sha256"] == sha(raw)


def test_live_probe_checks_capacity_and_program_bytes_without_starting(tmp_path):
    images = prepare(tmp_path)
    marker = script(tmp_path, "私有.exe", "touch CALLED")
    digest = sha(marker.read_bytes())
    doc = probe(
        tmp_path,
        0,
        "pair",
        "--images",
        images,
        "--full",
        "--width",
        5,
        "--height",
        4,
        "--ref-program",
        marker,
        "--cand-program",
        marker,
    )
    d = doc["detail"]
    assert d["ref_program_sha256"] == d["cand_program_sha256"] == digest
    assert d["capacity"] == load(tmp_path / "spec/capacity.json")
    suite = tmp_path / "spec/suite.json"
    assert d["suite_sha256"] == sha(suite.read_bytes())
    probe(tmp_path, 0, "capture", "--images", images, "--suite", suite, "--program", marker)
    assert not (tmp_path / "CALLED").exists()
    oversize = probe(tmp_path, 2, "pair", "--images", images, "--width", 8192, "--height", 8192)
    assert oversize["error"]["code"] == "LIMIT"
    assert oversize["error"]["object"] == "target_wh"
    image = next(Path(images).iterdir())
    Image.new("RGB", (5, 4)).save(image, format="JPEG")
    changed = probe(tmp_path, 2, "capture", "--images", images, "--suite", suite)
    assert changed["error"]["reason"] == "SOURCE_MISMATCH"
    jpeg = probe(tmp_path, 2, "pair", "--images", images)
    assert jpeg["error"]["object"] == "--images"
    assert jpeg["error"]["reason"] == "UNSUPPORTED_FORMAT" and "PNG" in jpeg["next_step"]


@pytest.mark.parametrize("profile", ["pair", "compare", "diff", "capture"])
def test_machine_parse_failures_redact_and_never_write(tmp_path, profile):
    err = probe(tmp_path, 2, profile, "--私有")
    assert err["error"]["reason"] == "INVALID_ARGUMENT"


@pytest.mark.parametrize("target", ["pair", "compare"])
def test_preflight_respects_live_build_guard(tmp_path, target):
    from test_live import ENV

    if target == "pair":
        inputs = ("--images", prepare(tmp_path))
    else:
        fixture(tmp_path, ["N1_pass"])
        inputs = FILES
    before = tree(tmp_path)
    p = invoke(2, "preflight", target, *inputs, "--answer=3", cwd=tmp_path, env=ENV)
    doc = json.loads(p.stdout)
    validate("answer-v3", doc)
    assert doc["error"]["reason"] == "BUILD_REQUIRED"
    assert doc["error"]["can_continue"] is False and "pixelaudit ci" in doc["next_step"]
    assert doc["status"] == "ERROR" and not p.stderr
    assert before == tree(tmp_path)


@pytest.mark.parametrize("missing", [True, False])
@pytest.mark.parametrize("preflight", [True, False])
def test_both_entries_checked_before_any_execution(tmp_path, preflight, missing):
    pictures = prepare(tmp_path)
    marker = tmp_path / "called"
    exe = script(tmp_path, "trusted", f"touch {shlex.quote(str(marker))}")
    other = tmp_path / "new"
    if not missing:
        other.write_text("not executable")
        other.chmod(0o600)
    args = ["preflight", "pair"] if preflight else ["pair", "-o", "attempt"]
    before = tree(tmp_path)
    p = invoke(
        2,
        *args,
        "--images",
        pictures,
        "--ref-program",
        exe,
        "--cand-program",
        other,
        "--answer=3",
        cwd=tmp_path,
        env=LOCAL,
    )
    doc = json.loads(p.stdout)
    validate("answer-v3", doc)
    assert doc["error"]["object"] == "--cand-program"
    if missing:
        assert doc["error"]["reason"] == "INPUT_MISSING"
    else:
        assert "执行" in doc["next_step"]
    assert not p.stderr and not marker.exists() and tree(tmp_path) == before


def test_synthetic_suite_is_not_a_live_capture_plan(tmp_path):
    images = prepare(tmp_path)
    program = script(tmp_path, "私有.exe", "touch CALLED")
    live = tmp_path / "spec/suite.json"
    synthetic = tmp_path / "local.json"
    synthetic.write_text(json.dumps({**load(live), "kind": "synthetic"}))
    args = ("capture", "--images", images, "--program", program, "--suite")
    bad = probe(tmp_path, 2, *args, synthetic)
    assert bad["error"]["object"] == "--suite" and bad["error"]["code"] == "SCHEMA"
    assert bad["error"]["reason"] == "CAPTURED_SUITE_REQUIRED"
    assert all(x in bad["next_step"] for x in ("captured", "init", "synthetic", "compare"))
    probe(tmp_path, 0, *args, live)
    assert not (tmp_path / "CALLED").exists()
