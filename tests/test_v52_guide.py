"""Drive guide through the actual binary, using only fresh local paths."""

import pytest
from PIL import Image
from test_protocol import Pair, load, sha
from test_v5_guide import replace_after_preview

from integration.public.assertions import batch_args, invoke, views


def guide(root, code, *lines):
    return invoke(root, code, "guide", stdin="".join(f"{s}\n" for s in lines)).stderr.decode()


@pytest.mark.parametrize("bad", ["1e-400", "-1e-400"])
def test_no_implicit_zero_tolerance(tmp_path, bad):
    Pair(tmp_path).prepare()
    files = [tmp_path / side / "data/model_input-None.npy" for side in ("r", "c")]
    out = tmp_path / "review.html"
    text = guide(tmp_path, 0, 2, *files, out, "t", bad, "1e-6", bad, "0.0", "y")
    assert text.count("重新输入") == 2
    (page,) = views(out)
    assert (page["agent"]["atol"], page["agent"]["rtol"]) == (1e-6, 0)


def test_warn_about_observed_colours_before_confirmation(tmp_path):
    Pair(tmp_path).prepare()
    out = tmp_path / "report"
    text = guide(tmp_path, 0, 3, *batch_args(tmp_path)[1::2], out, "q")
    assert "边带色值" in text.split("确认执行")[0]
    assert "取消" in text and not out.exists()


def batch_fixture(root, *, failing=False):
    folder = root / "标准 批次 $(touch forbidden)"
    records = Pair(folder, ids=("normal", "target"))
    original = folder / "originals"
    original.mkdir()
    for i, key in enumerate(records.ids):
        png = original / (key + ".png")
        Image.fromarray(records.image()).save(png)
        checksum = sha(png.read_bytes())
        records.suite["cases"][i]["source_sha256"] = checksum
        for side in ("r", "c"):
            records.item(side, i)["source_sha256"] = checksum
    if failing:
        records.put("c", "model_input", records.tensor(0.25), index=1)
    records.prepare()
    for side, name in (("r", "reference"), ("c", "candidate")):
        (folder / side).rename(folder / name)
    return folder


def inventory(path):
    return {p.relative_to(path): sha(p.read_bytes()) for p in path.rglob("*") if p.is_file()}


@pytest.mark.parametrize("rc", [0, 1, 2])
def test_standard_batch_and_read_only_inspection(tmp_path, rc):
    records = batch_fixture(tmp_path, failing=rc == 1)
    if rc == 2:
        (records / "originals/target.png").unlink()
    before = inventory(records)
    result = tmp_path / "离线 结果"
    text = guide(tmp_path, rc, 5, f'"{records}"', result, "y")
    assert all(word in text for word in ("标准批次", "原件", "originals", "PNG", "边带色值"))
    assert before == inventory(records) and not (tmp_path / "forbidden").exists()
    invoke(tmp_path, rc, "compare", "--batch", records, "-o", "direct")
    for file in ("report.json", "review.json", "explain.json", "attachments.json"):
        assert (result / file).read_bytes() == (tmp_path / "direct" / file).read_bytes()
    assert (result / "index.html").is_file()
    review = load(result / "review.json")
    assert review["status"] == ("PASS", "DIFF", "INCOMPLETE")[rc]
    assert review["originals"]["verified"] == 2 - int(rc == 2)

    # The directory moves. No access to the source paths is needed. Selecting
    # the passing control must still preserve the original batch's exit code.
    result = result.rename(tmp_path / "复核 副本")
    records.rename(tmp_path / "relocated")
    before = inventory(tmp_path)
    for selection, args in [("", []), ("#1", ["--sample", 1]), ("2", ["--sample", 2])]:
        direct = invoke(tmp_path, rc, "inspect", result, *args)
        transcript = invoke(tmp_path, rc, "guide", stdin=f"6\n{result}\n{selection}\ny\n")
        text = transcript.stderr.decode()
        assert "不重读" in text and "--expect" in text and "--previous" in text
        assert direct.stdout == transcript.stdout and direct.stderr in transcript.stderr
        assert direct.stdout or direct.stderr
    assert inventory(tmp_path) == before


@pytest.mark.parametrize(
    "member", ["suite.json", "policy.json", "reference/run.json", "candidate/run.json"]
)
def test_standard_batch_binds_preview_bytes(tmp_path, member):
    records = batch_fixture(tmp_path, failing=True)
    path = records / member
    replacement = {path: path.read_bytes() + b"\n"}
    if member == "suite.json":
        for side in ("reference", "candidate"):
            run = records / side / "run.json"
            replacement[run] = dict(load(run), suite_sha256=sha(replacement[path]))
    rc, error = replace_after_preview(tmp_path, replacement, (5, records, "audit"))
    assert rc == 2 and "重新" in error and not (tmp_path / "audit").exists()
    invoke(tmp_path, 1, "compare", "--batch", records, "-o", "control")


def test_guided_batch_and_inspection_cancel_retry_and_restrict_output(tmp_path):
    records = batch_fixture(tmp_path)
    before = inventory(tmp_path)
    for tail in [(), ("q",), ("n",)]:
        assert "取消" in guide(tmp_path, 0, 5, records, "cancelled", *tail)
    assert inventory(tmp_path) == before
    audit = tmp_path / "audit"
    rejected = [records / member / "no" for member in ("reference", "candidate", "originals")]
    text = guide(tmp_path, 0, 5, tmp_path / "missing", records, *rejected, audit, "y")
    assert text.count("重新输入") == 4 and not any(p.exists() for p in rejected)
    before = inventory(tmp_path)
    for tail in [(), ("q",), ("1",), ("1", "q"), ("1", "n")]:
        assert "取消" in guide(tmp_path, 0, 6, audit, *tail)
    text = guide(tmp_path, 0, 6, records, audit, 0, -1, "q")
    assert "review.json" in text and "旧版" in text and text.count("重新输入") == 3
    assert inventory(tmp_path) == before
