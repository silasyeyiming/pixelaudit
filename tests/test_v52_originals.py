"""Black-box original PNG identity checks. All evidence is generated locally."""

import json
import os
import zlib
from io import BytesIO

import pytest
from PIL import Image
from test_protocol import Pair, invoke, load, sha


def png(size=(5, 4), color=0):
    stream = BytesIO()
    Image.new("RGB", size, color).save(stream, format="PNG")
    return stream.getvalue()


def fixture(tmp_path, ids=("z-control", "a-input")):
    p = Pair(tmp_path / "现场 记录", ids)
    p.originals = p.root / "原始 PNG"
    p.originals.mkdir()
    # Independent files with identical bytes are allowed. Input orders disagree.
    for i, case in enumerate(p.suite["cases"]):
        source = png()
        (p.originals / (case["id"] + ".png")).write_bytes(source)
        for row in case, p.item("r", i), p.item("c", i):
            row["source_sha256"] = sha(source)
    p.runs["r"]["cases"].reverse()
    return p


def check(p, code, *, previous=None, originals=True, fail=None, html=False):
    p.prepare()
    p.n += 1
    p.out = p.root / f"报告 {p.n}"
    cmd = ["recheck", "--previous", previous] if previous else ["compare"]
    cmd += ["--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c"]
    if originals:
        cmd += ["--originals", p.originals]
    if not html:
        cmd.append("--no-html")
    run = invoke(code, *cmd, "--agent", "--explain", "-o", p.out, cwd=p.root)
    brief = json.loads(run.stdout)
    assert brief["exit_code"] == code
    if fail:
        assert brief["status"] == "ERROR" and brief["error"]["code"] == fail
        assert not p.out.exists()
        return
    assert brief["status"] != "ERROR", brief
    report = load(p.out / "report.json")
    assert report["exit_code"] == code
    assert brief["status"] == report["status"] == ["PASS", "DIFF", "INCOMPLETE"][code]
    if originals:
        assert report["schema"] == 2
        audit = report["originals"]
        assert audit["format"] == "pixelaudit.originals/1"
        assert [c["sample"] for c in audit["cases"]] == list(range(1, len(p.ids) + 1))
    else:
        assert report["schema"] == 1 and "originals" not in report
    return report, brief


def test_same_decoded_pixels_but_other_png_bytes(tmp_path):
    p = fixture(tmp_path)
    # Re-encode exactly the same RGB pixels at another compression level.
    path = p.originals / "a-input.png"
    Image.new("RGB", (5, 4)).save(path, compress_level=0)
    changed = sha(path.read_bytes())
    assert changed != sha(png())
    check(p, 0, originals=False)
    report, brief = check(p, 2)
    bad, good = report["originals"]["cases"]
    assert bad == dict(
        sample=1,
        sha256=changed,
        decoded=True,
        wh=[5, 4],
        size_match=True,
        suite_match=False,
        ref_match="MISMATCH",
        cand_match="MISMATCH",
        reason="HASH_MISMATCH",
    )
    assert good["sha256"] == sha(png()) and good["reason"] is None
    assert report["cases"][1]["status"] == "PASS"
    assert brief["attachments"]["verified"] == 16
    assert brief["summary"]["confirmed_diff"] == 0
    reject_cross_source(report["cases"][0], load(p.out / "explain.json")["cases"][0])


def reject_cross_source(case, trial):
    assert case["status"] == case["final_input"] == "INCOMPLETE"
    for stage in case["stages"].values():
        assert "ORIGINAL_INVALID" in stage["codes"]
        assert stage["metrics"] is None
    assert trial["padding"]["status"] == trial["fp16"]["status"] == "UNAVAILABLE"


def row(p, side, case="a-input"):
    return next(record for record in p.runs[side]["cases"] if record["id"] == case)


def broken_stream():
    # Leave structure, lengths and all chunk CRCs valid. Header inspection alone
    # cannot tell that the image data is undecodable.
    data = bytearray(png())
    i = data.index(b"IDAT")
    end = i + 4 + int.from_bytes(data[i - 4 : i], "big")
    data[i + 4] = 0
    data[end : end + 4] = zlib.crc32(data[i:end]).to_bytes(4, "big")
    return bytes(data)


@pytest.mark.parametrize(
    "payload,reason,wh",
    [
        (png()[:-1], "INVALID_PNG", None),
        (broken_stream(), "INVALID_PNG", None),
        (png((6, 4)), "SIZE_MISMATCH", [6, 4]),
        (png((8193, 1)), "LIMIT", None),
    ],
)
def test_matching_digests_still_require_valid_image_and_extent(tmp_path, payload, reason, wh):
    p = fixture(tmp_path)
    (p.originals / "a-input.png").write_bytes(payload)
    for record in (p.suite["cases"][1], row(p, "c"), row(p, "r")):
        record["source_sha256"] = sha(payload)
    report, brief = check(p, 2)
    item = report["originals"]["cases"][0]
    assert item["sha256"] == sha(payload) and item["suite_match"] is True
    assert item["ref_match"] == item["cand_match"] == "MATCH"
    assert item["reason"] == reason and item["wh"] == wh
    assert item["decoded"] is (wh is not None)
    assert item["size_match"] is (False if wh else None)
    assert brief["attachments"]["verified"] == 16 and brief["summary"]["passed"] == 1
    reject_cross_source(report["cases"][0], load(p.out / "explain.json")["cases"][0])


@pytest.mark.parametrize(
    "kind,reason",
    [
        ("missing", "MISSING"),
        ("case", "ALIAS"),
        ("hardlink", "ALIAS"),
        ("symlink", "UNSAFE_PATH"),
        ("directory", "UNSAFE_PATH"),
        ("fifo", "UNSAFE_PATH"),
        ("big", "LIMIT"),
    ],
)
def test_unsafe_or_absent_png_blocks_only_that_sample(tmp_path, kind, reason):
    p = fixture(tmp_path)
    path = p.originals / "a-input.png"
    outside = p.root / "another.png"
    path.rename(outside)
    if kind == "case":
        outside.rename(p.originals / "A-Input.PNG")
    elif kind == "hardlink":
        path.hardlink_to(outside)
    elif kind == "symlink":
        path.symlink_to(outside)
    elif kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "big":
        with path.open("xb") as f:
            f.truncate((256 << 20) + 1)
    p.put("c", "model_input", p.tensor(1), index=1)
    report, brief = check(p, 2)
    item = report["originals"]["cases"][0]
    assert report["originals"]["extra"] == int(kind == "case")
    assert item["reason"] == reason
    assert item["ref_match"] == item["cand_match"] == "UNCHECKED"
    assert all(item[k] is None for k in ("sha256", "decoded", "wh", "size_match", "suite_match"))
    assert brief["summary"]["input_diff"] == 0 and brief["summary"]["passed"] == 1
    assert brief["attachments"]["verified"] == 16
    reject_cross_source(report["cases"][0], load(p.out / "explain.json")["cases"][0])


def test_case_aliases_do_not_reuse_or_guess_a_file(tmp_path):
    p = fixture(tmp_path, ("alpha", "Alpha", "z-control"))
    report, brief = check(p, 2)
    assert [v["reason"] for v in report["originals"]["cases"]] == ["ALIAS", "ALIAS", None]
    assert brief["summary"]["passed"] == 1


def test_extra_entries_block_batch_even_when_individuals_pass(tmp_path):
    p = fixture(tmp_path)
    (p.originals / "other").mkdir()
    (p.originals / "other/a-input.png").write_bytes(png())
    (p.originals / ".hidden").write_bytes(b"")
    (p.originals / "not-a-file").symlink_to("absent")
    report, brief = check(p, 2)
    assert report["originals"]["extra"] == 3
    assert report["errors"] == ["CASE_SET"] and brief["summary"]["passed"] == 2
    assert all(c["status"] == "PASS" for c in report["cases"])


@pytest.mark.parametrize("side,field", [("r", "ref_match"), ("c", "cand_match")])
@pytest.mark.parametrize("claim", ["MISMATCH", "INVALID", "NO_RECORD"])
def test_match_actual_bytes_to_each_declaration(tmp_path, side, field, claim):
    p = fixture(tmp_path)
    record = row(p, side)
    if claim == "NO_RECORD":
        p.runs[side]["cases"].remove(record)
    else:
        record["source_sha256"] = "invalid" if claim == "INVALID" else sha(b"elsewhere")
    report, brief = check(p, 2, html=claim == "INVALID")
    bad, good = report["originals"]["cases"]
    assert bad[field] == claim and bad["suite_match"] is True
    assert {bad["ref_match"], bad["cand_match"]} == {claim, "MATCH"}
    assert bad["reason"] == "SOURCE_MISMATCH" and good["reason"] is None
    assert all(s["metrics"] is None for s in report["cases"][0]["stages"].values())
    assert brief["attachments"]["verified"] == (12 if claim == "NO_RECORD" else 16)


def test_conflicting_original_and_independent_attachment_error(tmp_path):
    p = fixture(tmp_path)
    data = png(color=17)
    (p.originals / "a-input.png").write_bytes(data)
    row(p, "c")["source_sha256"] = sha(data)
    row(p, "r")["stages"]["resized"]["sha256"] = sha(b"not-this-attachment")
    p.put("c", "model_input", p.tensor(1), index=0)
    report, brief = check(p, 2)
    bad = report["originals"]["cases"][0]
    assert (bad["ref_match"], bad["cand_match"], bad["suite_match"]) == ("MISMATCH", "MATCH", False)
    assert bad["reason"] == "HASH_MISMATCH"
    assert brief["attachments"]["failed"] == 1 and brief["attachments"]["verified"] == 15
    assert report["cases"][1]["status"] == "DIFF"
    assert brief["summary"]["input_diff"] == 1
    reject_cross_source(report["cases"][0], load(p.out / "explain.json")["cases"][0])


@pytest.mark.parametrize("kind", ["absent", "symlink", "invalid-id"])
def test_directory_and_suite_must_be_valid(tmp_path, kind):
    p = fixture(tmp_path)
    if kind == "invalid-id":
        p.suite["cases"][0]["id"] = "../outside"
        (p.root / "outside.png").write_bytes(png())
    else:
        path = p.originals.rename(p.root / "elsewhere")
        if kind == "symlink":
            p.originals.symlink_to(path, target_is_directory=True)
    check(p, 2, fail="INPUT_READ")


def test_failed_original_is_not_a_recovery_or_a_new_baseline(tmp_path):
    p = fixture(tmp_path, ("z-normal", "recover", "missing"))
    for i in (1, 2):
        p.put("c", "model_input", p.tensor(1), index=i)
    check(p, 1)
    previous = p.out / "report.json"
    before = previous.read_bytes()
    for i in (1, 2):
        p.put("c", "model_input", p.tensor(0), index=i)
    p.runs["c"]["run_id"] = "next"
    (p.originals / "missing.png").unlink()
    _, brief = check(p, 2, previous=previous)
    assert brief["changes"] == dict(resolved=1, unverified=1, new=0, persistent=0, unchanged=1)
    assert [c["change"] for c in load(p.out / "changes.json")["cases"]] == [
        "unverified",
        "resolved",
        "unchanged",
    ]
    damaged = p.out / "report.json"
    (p.originals / "missing.png").write_bytes(png())
    p.runs["c"]["run_id"] = "again"
    check(p, 2, previous=damaged, fail="BASELINE_CHANGED")
    check(p, 0, previous=previous)
    assert previous.read_bytes() == before


@pytest.mark.parametrize("was_checked", [True, False])
def test_recheck_must_keep_originals_scope(tmp_path, was_checked):
    p = fixture(tmp_path)
    check(p, 0, originals=was_checked)
    p.runs["c"]["run_id"] = "next"
    check(p, 2, previous=p.out / "report.json", originals=not was_checked, fail="BASELINE_CHANGED")


def test_batch_and_explicit_originals_agree(tmp_path):
    p = fixture(tmp_path)
    expected, _ = check(p, 0)
    (p.root / "r").rename(p.root / "reference")
    (p.root / "c").rename(p.root / "candidate")
    p.originals.rename(p.root / "originals")
    out = p.root.parent / "输出 报告"
    proc = invoke(0, "compare", "--batch", p.root, "--no-html", "--json", "-o", out)
    assert json.loads(proc.stdout) == load(out / "report.json") == expected
    assert load(out / "explain.json") == load(p.out / "explain.json")


def test_invalid_source_text_is_not_a_digest_prefix(tmp_path):
    p = fixture(tmp_path)
    secret = "PRIVATE-NOTE-DO-NOT-COPY"
    row(p, "c")["source_sha256"] = secret
    _, brief = check(p, 2, html=True)
    assert secret[:12] not in json.dumps(brief)
    assert secret[:12] not in (p.out / "index.html").read_text()


@pytest.mark.parametrize(
    "changed",
    [
        {"sample": 2},
        {"sha256": sha(b"another")},
        {"wh": [6, 4]},
        {"reason": "MISSING"},
        {"decoded": False},
        {"ref_match": "MISMATCH"},
        {"size_match": False},
        {"suite_match": False},
    ],
)
def test_impossible_previous_original_never_supports_recovery(tmp_path, changed):
    p = fixture(tmp_path)
    p.put("c", "model_input", p.tensor(1), index=1)
    report, _ = check(p, 1)
    report["originals"]["cases"][0].update(changed)
    historical = p.root / "spliced.json"
    historical.write_text(json.dumps(report))
    p.put("c", "model_input", p.tensor(), index=1)
    p.runs["c"]["run_id"] = "next"
    check(p, 2, previous=historical, fail="BASELINE_CHANGED")
