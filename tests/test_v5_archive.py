"""Independent, offline verification of selected samples and historical bindings."""

import json
import shutil
import subprocess
import sys

import pytest
from test_protocol import ROOT, Pair
from test_v3_ci import check_summary, run_ci
from test_v3_ci import checkout as checkout
from test_v4_archive import alter
from test_v5_trust import mixed, run

from examples.archive import main
from examples.verify_handoff import verify
from integration.public.assertions import batch_args, invoke, views


def check_cli(path, folder, old, ok):
    p = subprocess.run(
        [
            sys.executable,
            "-I",
            ROOT / "examples/verify_handoff.py",
            path,
            folder,
            *(["--previous", old] if old else []),
        ],
        capture_output=True,
        timeout=10,
    )
    assert (p.returncode == 0) is ok
    if ok:
        assert json.loads(p.stdout)["captures_rechecked"] is False
    else:
        assert p.returncode == 2 and p.stdout == b"" and str(path).encode() not in p.stderr


def test_same_current_does_not_authorize_exchange_of_histories(tmp_path):
    p = Pair(tmp_path)
    old = []
    for fill in (1, 0):
        p.runs["c"]["run_id"] = f"old-{fill}"
        p.put("c", "model_input", p.tensor(fill))
        p.check(fill)
        old.append(p.out / "report.json")
    p.runs["c"]["run_id"] = "third"
    briefs = []
    for i in range(2):
        brief, _, _ = run(p, "PASS", sample=1, prev=old[i], label=str(i))
        path = tmp_path / f"summary-{i}.json"
        path.write_text(json.dumps(brief))
        check_cli(path, tmp_path / str(i), old[i], True)
        briefs.append(path)
    assert (tmp_path / "0/report.json").read_bytes() == (tmp_path / "1/report.json").read_bytes()
    for i in range(2):
        folder = tmp_path / str(i)
        check_cli(briefs[i], folder, None, False)
        check_cli(briefs[1 - i], folder, old[i], False)
        check_cli(briefs[i], folder, old[1 - i], False)
        check_cli(briefs[1 - i], folder, old[1 - i], False)
        changes = folder / "changes.json"
        changes.write_bytes(changes.read_bytes() + b" ")
        check_cli(briefs[i], folder, old[i], False)


def test_selected_handoff_with_and_without_html(tmp_path):
    brief, _, _ = run(mixed(tmp_path), "INCOMPLETE", sample=4)
    path = tmp_path / "copy.json"
    folder = tmp_path / "batch"
    path.write_text(json.dumps(brief))
    check_cli(path, folder, None, True)
    (folder / "index.html").rename(tmp_path / "saved.html")
    assert not verify(path, folder)["html"]
    link = tmp_path / "link"
    link.symlink_to(path)
    check_cli(link, folder, None, False)
    for key, value in (
        ("selected_sample", 1),
        ("omitted_cases", True),
        ("attachments_sha256", ""),
        ("report_sha256", None),
        ("error_counts", {}),
        ("changes_sha256", None),
    ):
        path.write_text(json.dumps(brief | {key: value}))
        check_cli(path, folder, None, False)
    path.write_text('{"selected_sample":4,' + json.dumps(brief)[1:])
    check_cli(path, folder, None, False)
    path.write_text(json.dumps(brief))
    audit = folder / "attachments.json"
    audit.write_bytes(audit.read_bytes() + b" ")
    check_cli(path, folder, None, False)


def headless(p, rc, sample=None, previous=None):
    p.prepare()
    folder = p.root / "headless"
    proc = invoke(
        p.root,
        rc,
        "recheck" if previous else "compare",
        *batch_args(p.root, previous),
        "--agent",
        "--no-html",
        *(("--sample", sample) if sample else ()),
        "-o",
        folder,
    )
    path = p.root / "stdout.json"
    path.write_bytes(proc.stdout)
    return path, folder


@pytest.mark.parametrize("history", [False, True])
@pytest.mark.parametrize("sample", [None, 1])
def test_headless_keeps_the_requested_projection(tmp_path, history, sample):
    p = Pair(tmp_path)
    old = None
    if history:
        p.put("c", "model_input", p.tensor(0.5))
        p.check(1)
        old = p.out / "report.json"
        assert not (p.out / "handoff.json").exists()
        p.runs["c"]["run_id"] = "fresh"
        p.put("c", "model_input", p.tensor())
    path, folder = headless(p, 0, sample, old)
    assert not (folder / "index.html").exists()
    brief = json.loads(path.read_bytes())
    assert json.loads((folder / "handoff.json").read_bytes()) == brief
    assert brief.get("selected_sample") == sample
    check_cli(path, folder, old, True)
    assert verify(path, folder, old)["binding"] == "MATCH"


@pytest.mark.parametrize("kind", ["advice", "focus", "contract", "extra", "omission", "numeric"])
def test_headless_rejects_misleading_projections(tmp_path, kind):
    path, folder = headless(mixed(tmp_path), 2, 2)
    brief = json.loads(path.read_bytes())
    item = brief["cases"][0]
    assert item["sample"] == 2
    if kind == "advice":
        brief["next_step"] = "所有异常均已解决，可以放行。"
    elif kind == "focus":
        item["focus"]["model_input"]["first_at_xyc"] = [3, 2, 1]
    elif kind == "contract":
        item["checks"]["model_input"]["contract"]["cand"] = ["ABI"]
    elif kind == "extra":
        brief["producer"] = {"name": "added identity"}
    elif kind == "omission":
        del item["next_step"]
    elif kind == "numeric":
        item["checks"]["model_input"]["numeric"] = "EQUAL"
    path.write_text(json.dumps(brief))
    check_cli(path, folder, None, False)


def test_headless_does_not_authenticate_the_same_file(tmp_path):
    path, folder = headless(mixed(tmp_path), 2, 2)
    original = folder / "handoff.json"
    check_cli(original, folder, None, False)
    alias = tmp_path / "alias"
    alias.hardlink_to(original)
    check_cli(alias, folder, None, False)
    check_cli(path, folder, None, True)


def test_missing_projection_is_only_a_partial_binding(tmp_path):
    brief, _, _ = run(mixed(tmp_path), "INCOMPLETE", sample=2)
    path = tmp_path / "copy.json"
    path.write_text(json.dumps(brief))
    folder = tmp_path / "batch"
    assert not (folder / "handoff.json").exists()
    (folder / "index.html").rename(tmp_path / "saved.html")
    assert verify(path, folder)["binding"] == "PARTIAL"
    proc = subprocess.run(
        [sys.executable, "-I", ROOT / "examples/verify_handoff.py", path, folder],
        capture_output=True,
        timeout=10,
    )
    assert proc.returncode == 2 and json.loads(proc.stdout)["binding"] == "PARTIAL"


def test_demo_uses_only_a_unique_view_of_the_bound_suite(tmp_path):
    demo = tmp_path / "demo"
    invoke(tmp_path, 0, "demo", "-o", demo)
    page = demo / "index.html"
    entries = views(page)
    path = tmp_path / "clipboard.json"
    names = ["A-B-full", "A-D-input", "A-C-full", "A-E-full", "A-D-full"]
    for name, view in zip(names, entries, strict=True):
        previous = demo / "A-B-full/report.json" if name == "A-C-full" else None
        for brief in (view["agent"], view["agent"] | view["handoffs"][0]):
            path.write_text(json.dumps(brief))
            result = verify(path, demo / name, previous)
            assert result["binding"] == "MATCH" and result["html"]
            check_cli(path, demo / name, previous, True)
    source = demo / names[0]
    first = entries[0]["agent"]
    path.write_text(json.dumps(first | {"next_step": "changed"}))
    check_cli(path, source, None, False)
    path.write_text(json.dumps(first))
    ordinary = demo / "ordinary"
    shutil.copytree(source, ordinary)
    assert verify(path, ordinary)["binding"] == "PARTIAL"
    original = page.read_bytes()
    # Two views would now claim the very same report identity.
    page.write_bytes(
        original.replace(
            entries[1]["agent"]["report_sha256"].encode(), first["report_sha256"].encode()
        )
    )
    check_cli(path, source, None, False)
    page.write_bytes(original)
    suite = demo / "evidence/suite.json"
    suite.write_bytes(suite.read_bytes() + b" ")
    check_cli(path, source, None, False)


def test_abi_disclosure_only_copies_typed_declaration(tmp_path):
    p = Pair(tmp_path)
    p.item()["stages"]["model_input"]["channels"] = "BGR"
    brief, _, _ = run(p, "DIFF")
    info = brief["cases"][0]["checks"]["model_input"]
    assert info["numeric"] == "EQUAL"
    assert info["declared"] == {
        "ref": None,
        "cand": {"channels": "BGR", "layout": "NCHW", "dtype": "<f4"},
    }


def test_skipped_geometry_cannot_be_reported_missing(tmp_path):
    p = Pair(tmp_path)
    p.policy["mode"] = "input"
    (tmp_path / "c" / p.item()["stages"]["letterbox"]["file"]).unlink()
    brief, _, _ = run(p, "INCOMPLETE")
    case = brief["cases"][0]
    check = case["checks"]["letterbox"]
    assert check["ref"]["state"] == "VERIFIED"
    assert check["cand"] == {"state": "FAILED", "reason": "MISSING"}
    assert "几何" not in case["next_step"] and "附件" in case["next_step"]


def test_geometry_does_not_imply_missing_file_if_shapes_differ(tmp_path):
    p = Pair(tmp_path)
    del p.item()["geometry"]
    p.put("c", "letterbox", p.image()[:-1])
    brief, _, _ = run(p, "INCOMPLETE")
    case = brief["cases"][0]
    assert all(case["checks"]["letterbox"][s]["state"] == "VERIFIED" for s in ("ref", "cand"))
    assert case["stages"]["letterbox"]["metrics"] is None
    assert "几何" in case["next_step"] and "找回缺失的原始记录" not in case["next_step"]


def test_ci_rejects_injected_handoffs_and_unbound_audit(checkout):
    proc, job = run_ci(checkout)
    check_summary(job, proc, 0, "DIFF", "PASS", "created")
    archive = job / "reports.zip"
    archive.unlink()
    for folder in ("baseline", "verified"):
        target = job / folder / "index.html"
        original = target.read_bytes()
        changes = {
            "agent.attachments_sha256": "f" * 64,
            "agent.attachments.verified": 900,
            "agent.attachments.by_side.cand.model_input.declared": True,
            "agent.error_counts": {"VALUE": 900},
            "handoffs.0.selected_sample": True,
            "handoffs.0.cases.0.checks.decoded.numeric": "DIFF",
            "handoffs.0.cases.0.raw_pixels": [[255, 0, 255]],
        }
        if folder == "verified":
            for label in ("changes", "current", "previous"):
                changes[f"agent.{label}_sha256"] = "a" * 64
            changes["handoffs.0.cases.0.change"] = "persistent"
        for key, value in changes.items():
            target.write_bytes(alter(original, {key: value}))
            with pytest.raises(ValueError):
                main(job, control=folder == "baseline")
            assert not archive.exists()
            target.write_bytes(original)
    main(job)
    assert archive.is_file()


def test_verify_accepts_lossless_browser_serialization_only(tmp_path):
    brief, _, _ = run(mixed(tmp_path), "INCOMPLETE", sample=4)

    def browser_value(x):
        if type(x) is float and x.is_integer() and abs(x) < 2**53:
            return int(x)
        if isinstance(x, list):
            return [browser_value(y) for y in x]
        if isinstance(x, dict):
            return {k: browser_value(v) for k, v in x.items()}
        return x

    path = tmp_path / "clipboard.json"
    folder = tmp_path / "batch"
    copy = browser_value(brief)
    assert type(copy["rtol"]) is int and type(brief["rtol"]) is float
    path.write_text(json.dumps(copy))
    check_cli(path, folder, None, True)
    for bad in (
        copy | {"rtol": False},
        copy | {"rtol": 1e-20},
        copy | {"selected_sample": 4.0},
        copy | {"summary": copy["summary"] | {"passed": False}},
    ):
        path.write_text(json.dumps(bad))
        check_cli(path, folder, None, False)


@pytest.mark.parametrize("mix", ["reference", "geometry", "coverage", "shape"])
def test_relinked_history_cannot_change_a_verified_reference(tmp_path, mix):
    """Even a complete digest chain cannot excuse contradictory reference facts."""
    from test_protocol import load, write

    p = Pair(tmp_path)
    p.put("c", "model_input", p.tensor(), channels="BGR")
    p.check(1)
    old = p.out / "report.json"
    p.runs["c"]["run_id"] = "corrected"
    p.put("c", "model_input", p.tensor())
    path, folder = headless(p, 0, 1, old)
    check_cli(path, folder, old, True)
    previous = load(old)
    case = previous["cases"][0]
    stage = case["stages"]["model_input"]
    assert stage["cand_codes"] == ["ABI"] and not stage["ref_codes"]
    if mix == "reference":
        stage["ref_codes"], stage["cand_codes"] = ["ABI"], []
    elif mix == "geometry":
        case["ref_geometry"]["pad_ltrb"][0] += 1
    elif mix == "coverage":
        resized = case["stages"]["resized"]
        resized.update(status="SKIP", cand_shape=None, metrics=None)
    else:
        case["stages"]["decoded"]["ref_shape"][0] += 1
    old_digest = write(old, previous)
    delta = folder / "changes.json"
    new_digest = write(delta, load(delta) | {"previous_sha256": old_digest})
    for projection in (path, folder / "handoff.json"):
        write(
            projection,
            load(projection) | dict(previous_sha256=old_digest, changes_sha256=new_digest),
        )
    check_cli(path, folder, old, False)


def test_missing_reference_data_cannot_be_called_resolved(tmp_path):
    from test_protocol import load

    p = Pair(tmp_path)
    x = p.put("r", "model_input", p.tensor(1.5))
    p.check(1)
    old = p.out / "report.json"
    x.write_bytes(x.read_bytes() + b"corrupt")
    p.runs["c"]["run_id"] = "fresh"
    path, folder = headless(p, 2, 1, old)
    assert load(path)["cases"][0]["change"] == "unverified"
    check_cli(path, folder, old, True)
