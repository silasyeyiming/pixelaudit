"""Cross-check the user-facing verification command on real exported files."""

import json
import subprocess
import sys

import pytest
from test_protocol import BIN, ROOT, Pair
from test_v5_archive import check_cli

from examples.verify_handoff import verify
from integration.public.assertions import batch_args, invoke, views


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    folder = tmp_path_factory.mktemp("review") / "exercise"
    subprocess.run(
        [sys.executable, ROOT / "examples/review.py", folder, "--cli", BIN],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return folder


def test_full_exercise_includes_positive_and_negative_controls(pack):
    data = json.loads((pack / "evidence.json").read_bytes())
    assert data["kind"] == "synthetic"
    assert {k: v["status"] for k, v in data["results"].items()} == dict(
        before="DIFF", mixed="INCOMPLETE", regression="DIFF", corrected="PASS"
    )
    for name, expected in [
        ("regression", ["unchanged", "resolved", "persistent", "unchanged", "new"]),
        ("corrected", ["unchanged", "resolved", "resolved", "unchanged", "unchanged"]),
    ]:
        cases = json.loads((pack / name / "changes.json").read_bytes())["cases"]
        assert [x["change"] for x in cases] == expected
        assert verify(pack / (name + "-agent.json"), pack / name, pack / "before/report.json")[
            "explanation_bound"
        ]
    cases = json.loads((pack / "mixed/explain.json").read_bytes())["cases"]
    assert cases[0]["fp16"]["informative"] is False
    assert cases[1]["padding"]["status"] == "FILL_ONLY"
    assert cases[2]["fp16"]["status"] == "EXACT"
    assert cases[3]["fp16"]["reason"] == cases[3]["padding"]["reason"] == "SOURCE_MISMATCH"
    assert cases[4]["padding"]["regions"]["content"]["first_at_xyc"] == [46, 65, 1]


@pytest.mark.parametrize(
    "name,field",
    [
        ("mixed-sample-2", "padding"),
        ("mixed-sample-3", "fp16"),
        ("mixed-sample-4", "fp16"),
        ("mixed-sample-5", "padding"),
    ],
)
def test_verifier_rejects_fake_diagnostic_without_html(pack, tmp_path, name, field):
    original = pack / (name + ".json")
    out = pack / name
    assert verify(original, out)["explanation_bound"]
    forged = json.loads(original.read_bytes())
    path = tmp_path / "forged"
    forged["cases"][0]["explain"][field]["status"] = "PASS"
    path.write_text(json.dumps(forged))
    check_cli(path, out, None, False)
    forged = json.loads(original.read_bytes())
    forged["cases"][0]["checks"]["model_input"]["numeric"] = "WITHIN_TOLERANCE"
    path.write_text(json.dumps(forged))
    check_cli(path, out, None, False)
    forged = json.loads(original.read_bytes())
    del forged["explain_sha256"]
    path.write_text(json.dumps(forged))
    check_cli(path, out, None, False)


def test_verifier_checks_real_report_and_distinct_trial_files(pack, tmp_path):
    import shutil

    folder = tmp_path / "copy"
    shutil.copytree(pack / "mixed", folder)
    brief = pack / "mixed-sample-2.json"
    check_cli(brief, folder, None, True)
    for target in ("explain.json", "report.json", "index.html"):
        path = folder / target
        data = path.read_bytes()
        path.write_bytes((pack / "before" / target).read_bytes())
        check_cli(brief, folder, None, False)
        path.write_bytes(data)
    path = folder / "explain.json"
    path.write_bytes(path.read_bytes() + b" ")
    check_cli(brief, folder, None, False)


def test_arrays_do_not_leak_raw_hashes_or_support_padding(pack, tmp_path):
    doc = pack / "arrays-agent.json"
    page = pack / "arrays.html"
    check_cli(doc, page, None, True)
    brief = json.loads(doc.read_bytes())
    (view,) = views(page)
    trial = json.loads(view["explain_raw"])
    assert trial == view["explain"] and set(brief["explain"]) == {"fp16"}
    for side in ["ref", "cand"]:
        assert trial[side + "_sha256"] not in doc.read_text()
    forged = tmp_path / "forged.json"
    for field in ("report_sha256", "explain_sha256"):
        forged.write_text(json.dumps(brief | {field: "f" * 64}))
        check_cli(forged, page, None, False)
    brief["explain"]["fp16"]["unequal_elements"] = 1
    forged.write_text(json.dumps(brief))
    check_cli(forged, page, None, False)


@pytest.mark.parametrize("enabled", [False, True])
def test_large_report_preserves_first_and_last_handoff(tmp_path, enabled):
    p = Pair(tmp_path, ids=tuple(f"item-{i:02d}" for i in range(1, 65)))
    p.put("c", "model_input", p.tensor(1), index=63)
    p.prepare()
    args = batch_args(tmp_path) + ["--agent"] + (["--explain"] if enabled else [])
    output = tmp_path / "batch"
    batch = invoke(tmp_path, 1, "compare", *args, "-o", output)
    (view,) = views(output / "index.html")
    assert "handoffs" not in view and "handoffs_zlib" in view
    assert ("explain_zlib" in view) == enabled and "explain" not in view
    path = tmp_path / "brief.json"
    path.write_bytes(batch.stdout)
    assert verify(path, output)["explanation_bound"] == enabled
    for n in (1, 64):
        raw = invoke(tmp_path, 1, "compare", *args, "--sample", n, "-o", str(n), "--no-html").stdout
        path.write_bytes(raw)
        assert verify(path, output)["explanation_bound"] == enabled
        item = json.loads(raw)["cases"][0]
        assert item["sample"] == n and item["status"] == ("PASS" if n == 1 else "DIFF")
    html = output / "index.html"
    data = html.read_bytes()
    html.write_bytes(data.replace(b'"handoffs_zlib":"', b'"handoffs_zlib":"bad!', 1))
    check_cli(path, output, None, False)
