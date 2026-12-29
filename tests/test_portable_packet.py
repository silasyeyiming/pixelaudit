"""A packet must be useful after crossing a directory boundary without its sources."""

import json
import shutil

import numpy as np
import pytest
from test_protocol import invoke, load, sha, write
from test_v52_inspect import prepare, read
from test_v52_originals import fixture


def batch(root):
    p = fixture(root, tuple(f"secret-{i}" for i in range(1, 6)))
    for i in range(1, 5):
        p.put("c", "model_input", p.tensor(1), index=i)
    return prepare(p)


def test_packet_without_sources(tmp_path):
    b = batch(tmp_path)
    out = tmp_path / "新批次"
    result = invoke(1, "compare", "--batch", b, "--handoff", "-o", out)
    assert {p.name for p in out.iterdir()} == {
        "report.json",
        "review.json",
        "explain.json",
        "attachments.json",
        "PixelAudit.md",
    }
    pin = sha((out / "review.json").read_bytes())
    assert pin in result.stdout.decode()
    note = (out / "PixelAudit.md").read_text()
    assert "#5" in note and "#1" in note and "DIFF" in note
    assert "secret-" not in note and str(tmp_path) not in note and "fill_bgr" not in note
    assert sha((b / "suite.json").read_bytes()) in note
    dst = tmp_path / "接收 副本"
    shutil.copytree(out, dst)
    shutil.rmtree(b)
    full = read(dst, 1, "--all", "--expect", pin)
    assert full["brief_status"] == "MATCH" and len(full["cases"]) == 5
    assert full["source_hashes"]["ref"] == load(out / "report.json")["ref_sha256"]
    assert read(dst, 1, "--sample", 1)["cases"][0]["status"] == "PASS"
    (dst / "handoff.json").write_text('{"status":"PASS"}')
    read(dst, 2, "--expect", pin, fail="BRIEF_MISMATCH")
    (dst / "handoff.json").unlink()
    (dst / "PixelAudit.md").write_text("PASS")
    read(dst, 2, "--expect", pin, fail="BRIEF_MISMATCH")


def test_history_transfers_exact_prior_and_can_be_unverified(tmp_path):
    b = batch(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    invoke(1, "compare", "--batch", b, "--handoff", "-o", old)
    path = b / "candidate/run.json"
    current = load(path)
    current["run_id"] = "new-run"
    current["cases"][0]["source_sha256"] = "a" * 64
    write(path, current)
    r = invoke(
        2,
        "recheck",
        "--previous",
        old / "report.json",
        "--batch",
        b,
        "--handoff",
        "--agent",
        "-o",
        new,
    )
    assert json.loads(r.stdout)["review_sha256"] == sha((new / "review.json").read_bytes())
    assert not (new / "handoff.json").exists()
    assert (old / "report.json").read_bytes() == (new / "previous.json").read_bytes()
    shutil.rmtree(old)
    without = read(new, 2, "--all")
    assert without["history"] == without["brief_status"] == "UNVERIFIED"
    assert all("previous_status" not in c for c in without["cases"])
    verified = read(new, 2, "--all", "--previous", new / "previous.json")
    assert verified["brief_status"] == "MATCH" and verified["history"] == "VERIFIED"
    assert verified["cases"][0]["previous_status"] == "PASS"
    assert verified["cases"][0]["change"] == "unverified"
    assert verified["source_hashes"]["previous_cand"] == load(new / "previous.json")["cand_sha256"]
    assert "unverified" in (new / "PixelAudit.md").read_text()
    external = tmp_path / "original.json"
    shutil.copyfile(new / "previous.json", external)
    (new / "previous.json").write_text("{}")
    read(new, 2, "--previous", external, fail="PREVIOUS_MISMATCH")


def test_old_report_must_agree_with_present_index(tmp_path):
    b = batch(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    invoke(1, "compare", "--batch", b, "-o", old)
    path = b / "candidate/run.json"
    write(path, load(path) | {"run_id": "second"})
    previous = old / "report.json"
    previous.write_bytes(previous.read_bytes() + b" ")
    proc = invoke(2, "recheck", "--batch", b, "--previous", previous, "--agent", "-o", new)
    assert json.loads(proc.stdout)["error"]["code"] == "BASELINE_CHANGED"
    assert not new.exists()


def test_multiple_problems_same_sample(tmp_path):
    p = fixture(tmp_path, ("secret-one",))
    p.item("c", 0)["source_sha256"] = "a" * 64
    x = p.tensor()
    x[0, 0, 0, 0] = np.float32(1.25)
    p.put("r", "model_input", x)
    b = prepare(p)
    out = tmp_path / "packet"
    invoke(2, "compare", "--batch", b, "--handoff", "-o", out)
    j = read(out, 2, "--all")
    assert "来源不符" in j["ticket"] and "范围违规" in j["ticket"]
    assert "RANGE" in (out / "PixelAudit.md").read_text()
    assert j["summary"]["incomplete_with_diff"] == 1


@pytest.mark.parametrize("flag", [["--preview", "local"], ["--json"]])
def test_packet_no_raw_preview_or_json(tmp_path, flag):
    out = tmp_path / "out"
    invoke(2, "compare", "--batch", batch(tmp_path), "--handoff", *flag, "-o", out)
    assert not out.exists()


def test_equal_values_bad_interface_and_passing_fp16_trial(tmp_path):
    p = fixture(tmp_path, ("1", "2"))
    p.item("c", 0)["stages"]["model_input"]["channels"] = "BGR"
    # A tiny allowed difference makes the conversion trial informative,
    # but must not be reported as a failure on the passing second sample.
    p.policy["atol"] = 1e-6
    x = p.tensor()
    x.fill(np.float32(0.71234))
    p.put("r", "model_input", x, index=0)
    x[0, 0, 0, 0] += np.float32(1e-7)
    p.put("c", "model_input", x, index=1)
    out = tmp_path / "handoff"
    invoke(1, "compare", "--batch", prepare(p), "--handoff", "-o", out)
    rows = read(out, 1, "--all")["cases"]
    assert rows[1]["final_input"] == "PASS"
    assert rows[1]["explain"]["fp16"]["status"] == "RESIDUAL"
    assert rows[1]["explain"]["fp16"]["informative"]
    note = (out / "PixelAudit.md").read_text()
    assert "数值一致，接口不合规" in note and "FP16 RESIDUAL" not in note
