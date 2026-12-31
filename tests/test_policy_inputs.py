"""Application policies, unpaired values, and read-only checks of every comparison."""

import numpy as np
import pytest
from test_protocol import Pair, invoke, load, sha, validate, write


def config(p, layout="NCHW", limits=(-3, 3), mode="input"):
    p.policy.update(
        schema=2,
        mode=mode,
        atol=0,
        rtol=0.1,
        model_input=dict(dtype="<f4", layout=layout, channels="RGB", value_range=list(limits)),
    )


def audit(p, rc, *, previous=None, previous_run=None, more=()):
    p.prepare()
    p.n += 1
    p.out = p.root / f"check-{p.n}"
    action = ("compare",)
    if previous:
        action = ("recheck", "--previous", previous)
    if previous_run:
        action = ("recheck", "--previous-run", previous_run)
    invoke(
        rc,
        *action,
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "--explain",
        "-o",
        p.out,
        *more,
        cwd=p.root,
    )
    report = load(p.out / "report.json")
    validate("policy", load(p.root / "policy.json"))
    validate("report", report)
    assert report["exit_code"] == rc
    assert report["policy_sha256"] == sha((p.root / "policy.json").read_bytes())
    assert report["policy"] == load(p.root / "policy.json")
    reread(p.out, rc, previous or (p.out / "previous.json" if previous_run else None))
    return report["cases"][0]["stages"]["model_input"]


def reread(folder, rc, previous=None):
    args = ["--previous", previous] if previous else []
    out = invoke(rc, "inspect", folder, "--all", *args)
    assert b"MATCH" in out.stdout
    if previous:
        # Archive integrity is independent of an individual missing sample.
        assert b"VERIFIED" in out.stdout.splitlines()[0].split()


@pytest.mark.parametrize("cand,rc", [(-2.0, 0), (-1.85, 0), (2.0, 1)])
def test_negative_reference_reopens_and_rechecks(tmp_path, cand, rc):
    p = Pair(tmp_path)
    config(p)
    p.put("r", "model_input", p.tensor(-2))
    p.put("c", "model_input", p.tensor(cand))
    first = audit(p, rc)
    assert first["metrics"]["max_abs"] == abs(float(np.float32(cand)) + 2)
    assert first["metrics"]["different_pixels"] == rc * p.w * p.h
    assert first["ref_codes"] == first["cand_codes"] == []
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "fresh"
    p.put("c", "model_input", p.tensor(-2))
    audit(p, 0, previous=old)
    assert load(p.out / "changes.json")["cases"][0]["change"] == ("resolved" if rc else "unchanged")
    # Changing an otherwise valid policy without the original records is not a recheck.
    altered = load(old)
    altered["policy"]["model_input"]["value_range"] = [-4.0, 4.0]
    write(old, altered)
    assert b"REPORT_MISMATCH" in invoke(2, "inspect", old.parent).stderr


def test_legacy_policy_keeps_its_range_and_does_not_migrate_silently(tmp_path):
    p = Pair(tmp_path)
    p.policy["mode"] = "input"
    for key in ("r", "c"):
        p.put(key, "model_input", p.tensor(-2.0))
    stage = audit(p, 1)
    assert stage["ref_codes"] == stage["cand_codes"] == ["RANGE"]
    assert stage["metrics"]["max_abs"] == 0.0
    before = p.out / "report.json"
    config(p)
    assert audit(p, 0)["codes"] == []
    assert load(before)["policy_sha256"] != load(p.out / "report.json")["policy_sha256"]
    p.runs["c"]["run_id"] = "new-run"
    p.prepare()
    rejected = invoke(
        2,
        "recheck",
        "--previous",
        before,
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "other",
        cwd=tmp_path,
    )
    assert b"BASELINE_CHANGED" in rejected.stderr
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("layout", ["NCHW", "NHWC"])
@pytest.mark.parametrize(
    "ref,cand,limits,expected,ref_codes,cand_codes",
    [
        (-3, 3, (-3, 3), 1, [], []),
        (-3, -3, (-3, 3), 0, [], []),
        (3, 3, (-3, 3), 0, [], []),
        (-3.1, -3.1, (-3, 3), 1, ["RANGE"], ["RANGE"]),
        (3.1, 3.1, (-3, 3), 1, ["RANGE"], ["RANGE"]),
        (-3, -3.125, (-3, 3), 1, [], ["RANGE"]),
        (-3.125, -3, (-3, 3), 1, ["RANGE"], []),
        (float("nan"), 1, (-3, 3), 1, ["NONFINITE"], []),
        (1, float("-inf"), (-3, 3), 1, [], ["NONFINITE"]),
        (float("inf"), float("inf"), (-3, 3), 1, ["NONFINITE"], ["NONFINITE"]),
        # The reference may legitimately overflow the optional FP16 trial.
        (70000, 70000, (-70000, 70000), 0, [], []),
        # Rounding the reference to the nearest half can leave this narrow interval.
        (2.3333, 2.3333, (2.3332, 2.3334), 0, [], []),
        (2**-27, 0, (0, 2**-24), 1, [], []),
        (1.0e20, 2.0e20, (-1.5e20, 2.5e20), 1, [], []),
    ],
)
def test_policy_boundary_and_trials(
    tmp_path, layout, ref, cand, limits, expected, ref_codes, cand_codes
):
    p = Pair(tmp_path)
    config(p, layout=layout, limits=limits)
    for key, x in [("r", ref), ("c", cand)]:
        data = p.tensor(x)
        p.put(
            key,
            "model_input",
            data if layout == "NCHW" else data.transpose(0, 2, 3, 1),
            layout=layout,
        )
    stage = audit(p, expected)
    assert stage["ref_codes"] == ref_codes and stage["cand_codes"] == cand_codes
    if not np.isfinite([ref, cand]).all():
        assert stage["metrics"] is None
    else:
        ref, cand = float(np.float32(ref)), float(np.float32(cand))
        assert stage["metrics"]["max_abs"] == abs(ref - cand)
        assert stage["metrics"]["different_elements"] == p.tensor().size * int(
            abs(ref - cand) > 0.1 * abs(ref)
        )


@pytest.mark.parametrize("missing", ["r", "c"])
def test_missing_side_keeps_independent_contract_and_no_pair_metrics(tmp_path, missing):
    p = Pair(tmp_path)
    config(p)
    del p.item(missing)["stages"]["model_input"]
    other = "r" if missing == "c" else "c"
    a = p.tensor(-2)
    a.flat[:2] = [-4, np.nan]
    p.put(other, "model_input", a)
    stage = audit(p, 2)
    assert stage["metrics"] is None
    assert stage["ref_codes" if other == "r" else "cand_codes"] == ["NONFINITE", "RANGE"]
    assert stage["ref_codes" if missing == "r" else "cand_codes"] == ["MISSING"]


@pytest.mark.parametrize(
    "bad",
    [
        "absent",
        "legacy",
        "null",
        "same",
        "reverse",
        "extra",
        "hwc",
        "bgr",
        "uint8",
        "nonfinite",
        "underflow",
        "nan",
        "inf",
        "string",
        "too_many",
        "unknown_schema",
    ],
)
def test_schema_rejected_before_creating_any_output(tmp_path, bad):
    p = Pair(tmp_path)
    config(p)
    rule = p.policy["model_input"]
    if bad == "absent":
        del p.policy["model_input"]
    if bad == "legacy":
        p.policy["schema"] = 1
    if bad == "unknown_schema":
        p.policy["schema"] = 255
    if bad == "null":
        p.policy["model_input"] = None
    if bad == "extra":
        rule["extra"] = False
    if bad == "hwc":
        rule["layout"] = "HWC"
    if bad == "bgr":
        rule["channels"] = "BGR"
    if bad == "uint8":
        rule["dtype"] = "|u1"
    if bad in ("same", "reverse", "string", "too_many"):
        rule["value_range"] = {
            "same": [0, 0],
            "reverse": [2, -3],
            "string": ["-1", 1],
            "too_many": [-3, 0, 3],
        }[bad]
    replacements = {"nonfinite": "1e1000", "underflow": "-1e1000", "nan": "NaN", "inf": "Infinity"}
    if bad in replacements:
        rule["value_range"] = ["LOW", "HIGH"]
    p.prepare()
    if bad in replacements:
        path = tmp_path / "policy.json"
        raw = path.read_text().replace(
            '"LOW"', replacements[bad] if bad in ("underflow", "nan") else "-3"
        )
        raw = raw.replace('"HIGH"', replacements[bad] if bad not in ("underflow", "nan") else "3")
        path.write_text(raw)
    proc = invoke(
        2,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "out",
        cwd=tmp_path,
    )
    assert b"SCHEMA" in proc.stderr and not (tmp_path / "out").exists()


def test_value_tolerance_is_per_reference_element_not_the_global_bound(tmp_path):
    p = Pair(tmp_path)
    config(p, limits=(-10, 10))
    r, c = p.tensor(-2), p.tensor(-2)
    r.flat[:3] = [-8.0, -1.5, 0.0]
    c.flat[:3] = [-7.5, -1.375, 2**-20]
    p.put("r", "model_input", r)
    p.put("c", "model_input", c)
    stage = audit(p, 1)
    assert stage["metrics"]["max_at_xyc"] == [0, 0, 0]
    assert stage["metrics"]["different_elements"] == 1
    evidence = load(p.out / "evidence.json")["cases"][0]["current"]["model_input"]
    assert evidence["first_over_xyc"] == [2, 0, 0] and evidence["nonzero_elements"] == 3


@pytest.mark.parametrize("size", [(5, 4), (3, 3)])
def test_cross_layout_is_not_auto_corrected(tmp_path, size):
    p = Pair(tmp_path, size=size)
    config(p, "NHWC", mode="full")
    raw = p.tensor(-2)
    p.put("r", "model_input", raw.transpose(0, 2, 3, 1), layout="NHWC")
    p.put("c", "model_input", raw)
    stage = audit(p, 1)
    assert stage["metrics"] is None and stage["cand_codes"] == ["ABI"]
    assert ("SHAPE" in stage["codes"]) == (size != (3, 3))
    previous = p.out / "report.json"
    p.put("c", "model_input", raw.transpose(0, 2, 3, 1), layout="NHWC")
    p.runs["c"]["run_id"] = "new-physical-layout"
    audit(p, 0, previous=previous)
    assert load(p.out / "changes.json")["cases"][0]["change"] == "resolved"


@pytest.mark.parametrize(
    "first,second,change",
    [
        (0, 1, "new"),
        (1, 1, "persistent"),
        (1, 0, "resolved"),
        (0, 0, "unchanged"),
        (1, 2, "unverified"),
    ],
)
def test_history_distinguishes_changes_and_cannot_relabel_missing_as_fixed(
    tmp_path, first, second, change
):
    p = Pair(tmp_path)
    config(p, "NHWC", mode="full")
    for key in ("r", "c"):
        del p.item(key)["stages"]["resized"]
    source = p.tensor(-2).transpose(0, 2, 3, 1)
    p.put("r", "model_input", source, layout="NHWC")
    p.put("c", "model_input", -source if first else source, layout="NHWC")
    audit(p, first)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "verified-next"
    if second == 2:
        del p.item("c")["stages"]["model_input"]
    else:
        p.put("c", "model_input", -source if second else source, layout="NHWC")
    audit(p, second, previous=old)
    assert load(p.out / "changes.json")["cases"][0]["change"] == change


def test_tampered_physical_bounds_rejected_even_without_a_review_index(tmp_path):
    p = Pair(tmp_path)
    config(p, "NHWC", limits=(-6, -2))
    for key, value in [("r", -6), ("c", -2)]:
        p.put(key, "model_input", p.tensor(value).transpose(0, 2, 3, 1), layout="NHWC")
    audit(p, 1)
    detached = tmp_path / "detached.json"
    report = load(p.out / "report.json")
    metrics = report["cases"][0]["stages"]["model_input"]["metrics"]
    metrics["max_abs"] = metrics["mean_abs"] = 4.25
    write(detached, report)
    p.runs["c"]["run_id"] = "replicate"
    p.prepare()
    proc = invoke(
        2,
        "recheck",
        "--previous",
        detached,
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "out",
        cwd=tmp_path,
    )
    assert b"BASELINE_CHANGED" in proc.stderr and not (tmp_path / "out").exists()


@pytest.mark.parametrize("cand,rc", [(-1.85, 0), (2.0, 1)])
def test_handoff_keeps_the_extent_and_error_bound_of_the_declared_layout(tmp_path, cand, rc):
    from examples.verify_handoff import check_shared_facts
    from examples.verify_handoff import load as verified_load

    p = Pair(tmp_path, size=(5, 3))
    config(p, "NHWC")
    raw = p.tensor(-2).transpose(0, 2, 3, 1)
    other = raw.copy()
    other.flat[-1] = cand
    p.put("r", "model_input", raw, layout="NHWC")
    p.put("c", "model_input", other, layout="NHWC")
    stage = audit(p, rc, more=("--handoff",))
    assert stage["metrics"]["max_at_xyc"] == [4, 2, 2]
    assert (p.out / "PixelAudit.md").is_file()
    report, _ = verified_load(p.out / "report.json")
    check_shared_facts(report["cases"][0], report["policy"])


def test_recompute_instead_of_relabeling_an_older_engine(tmp_path):
    import shutil

    p = Pair(tmp_path)
    p.put("c", "model_input", p.tensor(0.5))
    audit(p, 1)
    old = load(p.out / "report.json")
    old["engine_version"] = "0.0.0"
    detached = tmp_path / "legacy.json"
    write(detached, old)
    shutil.copytree(tmp_path / "c", tmp_path / "before")
    p.put("c", "model_input", p.tensor())
    p.runs["c"]["run_id"] = "fixed"
    p.prepare()
    bad = invoke(
        2,
        "recheck",
        "--previous",
        detached,
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "stale",
        cwd=tmp_path,
    )
    assert b"BASELINE_CHANGED" in bad.stderr
    assert not (tmp_path / "stale").exists()
    audit(p, 0, previous_run="before")
    assert load(p.out / "changes.json")["cases"][0]["change"] == "resolved"
    assert load(p.out / "evidence.json")["history"]["mode"] == "RECOMPUTED"
