"""Guide trials are additional read-only evidence, never a new verdict."""

import numpy as np
from test_protocol import Pair

from integration.public.assertions import (
    SECRET,
    agent,
    batch_args,
    clean,
    exported,
    invoke,
    parse,
    sha,
    views,
)


def guided(root, rc, *answers):
    text = "".join(f"{answer}\n" for answer in (*answers, "y"))
    result = invoke(root, rc, "guide", stdin=text)
    assert "只读试算" in result.stderr.decode()


def test_guide_array_exact_download_and_optional_handoff(tmp_path):
    ref = np.full((1, 3, 2, 5), 0.3, dtype="<f4")
    names = [tmp_path / f"{SECRET} {n}.npy" for n in (1, 2)]
    for path, values in zip(names, (ref, ref.astype("<f2").astype("<f4")), strict=True):
        np.save(path, values)
    before = [sha(path.read_bytes()) for path in names]
    base = agent(tmp_path, "diff", "DIFF", *names)
    extra = agent(tmp_path, "diff", "DIFF", *names, "--explain")
    guided(tmp_path, 1, 2, *names, "guide.html")
    (v,) = views(tmp_path / "guide.html")
    assert v["agent"] == base and "explain" not in base
    (patch,) = v["handoffs"]
    assert base | patch == extra
    raw = v["explain_raw"].encode()
    assert raw.endswith(b"\n") and sha(raw) == extra["explain_sha256"]
    detail = parse(raw)
    clean(detail)
    assert detail == v["explain"] and detail["fp16"] == extra["explain"]["fp16"]
    assert (
        detail["fp16"]["status"] == "EXACT" and extra["metrics"]["different_elements"] == ref.size
    )
    assert [detail[s + "_sha256"] for s in ("ref", "cand")] == before
    assert before == [sha(path.read_bytes()) for path in names]
    assert detail["report_sha256"] == sha(exported(v)) == extra["report_sha256"]
    assert exported(v) == invoke(tmp_path, 1, "diff", *names, "--json").stdout


def test_guide_evidence_gap_survives_exact_trial(tmp_path):
    p = Pair(tmp_path, ids=(SECRET,))
    del p.item()["stages"]["decoded"]
    t = p.tensor(0.31)
    p.put("r", "model_input", t)
    p.put("c", "model_input", t.astype("<f2").astype("<f4"))
    p.prepare()
    args = batch_args(tmp_path)
    guided(tmp_path, 2, 3, *args[1::2], "guided")
    out = tmp_path / "guided"
    (v,) = views(out / "index.html")
    base = agent(tmp_path, "compare", "INCOMPLETE", *args, "-o", "base")
    selected = agent(
        tmp_path, "compare", "INCOMPLETE", *args, "--explain", "--sample", "1", "-o", "single"
    )
    assert v["agent"] == base and base | v["handoffs"][0] == selected
    raw = (out / "explain.json").read_bytes()
    assert parse(raw) == v["explain"] and sha(raw) == selected["explain_sha256"]
    assert raw == (tmp_path / "single/explain.json").read_bytes()
    assert not (tmp_path / "base/explain.json").exists()
    for f in ("report.json", "attachments.json", "analysis.json"):
        assert (out / f).read_bytes() == (tmp_path / "base" / f).read_bytes()
    (case,) = selected["cases"]
    assert case["checks"]["decoded"]["cand"]["state"] == "ABSENT"
    assert case["final_input"] == "DIFF" and case["explain"]["fp16"]["status"] == "EXACT"
    assert case["explain"]["padding"]["status"] == "NOT_APPLICABLE"


def test_guide_demo_separate_synthetic_evidence(tmp_path):
    guided(tmp_path, 0, 1, "demo")
    out = tmp_path / "demo"
    outputs = views(out / "index.html")
    assert len(outputs) == 5
    for v in outputs:
        raw = exported(v)
        doc = parse(raw)
        scene = out / f"A-{doc['cand_id']}-{doc['mode']}"
        trial = (scene / "explain.json").read_bytes()
        assert parse(trial) == v["explain"]
        assert v["explain"]["scope"] == "synthetic"
        assert v["explain"]["report_sha256"] == sha(raw)
        assert "explain_sha256" not in v["agent"]
        for data, patch in zip(v["explain"]["cases"], v["handoffs"], strict=True):
            assert patch["selected_sample"] == data["sample"]
            assert patch["explain_sha256"] == sha(trial)
            assert patch["cases"][0]["explain"] == {k: data[k] for k in ("padding", "fp16")}
