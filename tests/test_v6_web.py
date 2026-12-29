"""Real offline reports. Prepare with test dependencies, browse with local Chrome."""

import argparse
import base64
import json
import re
import subprocess
import sys
import zlib
from pathlib import Path

from test_v55_web import digest, embedded


def report(binary, root, name, code, *history):
    from v6_boundaries import FILES

    command = (
        "recheck" if any(x in ("--previous", "--previous-run") for x in history) else "compare"
    )
    proc = subprocess.run(
        [binary, command, *history, *FILES, "-o", name],
        cwd=root,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == code, proc
    return root / name / "index.html"


def test_equal_out_of_range_is_visible_without_changing_legacy_json(tmp_path):
    from test_protocol import BIN
    from test_v6_boundaries import unpack_page
    from v6_boundaries import EQUAL, fixture

    fixture(tmp_path, ["R1"])
    page = report(BIN, tmp_path, "report", 1)
    text = page.read_text()
    assert "connect-src 'none'" in text and "default-src 'none'" in text
    assert str(tmp_path) not in text
    legacy = embedded(page)["focus"]["items"][0]
    assert legacy["current"]["model_input"]["max_abs"] is None
    raw = json.loads((page.parent / "report.json").read_text())
    stage = raw["cases"][0]["stages"]["model_input"]
    assert stage["metrics"]["max_abs"] == 0 and stage["status"] == "DIFF"
    assert stage["ref_codes"] == stage["cand_codes"] == ["RANGE"]
    assert "answer3_zlib" in text and "首次数值超差" in text and "首次规范冲突" in text
    _, doc = unpack_page(page)
    model = doc["focus"]["items"][0]["current"]["stages"]["model_input"]
    assert {key: model["numeric"][key] for key in EQUAL} == EQUAL
    assert model["rules"]["ref"]["range"] == model["rules"]["cand"]["range"] == "CONFLICT"


def stages(path):
    """Read actual serialized /3 data without test dependencies in the browser environment."""
    (data,) = re.findall(r'"answer3_zlib":"([^"]+)"', path.read_text())
    return json.loads(zlib.decompress(base64.b64decode(data, validate=True)))


def test_web_history_carries_both_issues_and_redacted_copy(tmp_path):
    from test_protocol import BIN
    from v6_boundaries import fixture

    fixture(tmp_path, ["R6"])
    page = report(BIN, tmp_path, "audit", 1, "--previous-run", "prior")
    doc = stages(page)
    raw = json.dumps(doc)
    assert "copy-case-v3" in page.read_text() and "item-0001" not in raw
    assert str(tmp_path) not in raw and "data/" not in raw
    (row,) = doc["focus"]["items"]
    assert row["change"] == "persistent"
    assert {(i["code"], i["field"], i["change"]) for i in row["issues"]} == {
        ("ABI", "channels", "NO_LONGER_OBSERVED"),
        ("VALUE", None, "NEW"),
    }
    # Recomputed snapshots already have a complete evidence table, even
    # when the accompanying stdout must honor the older agent/JSON format.
    for mode in ("--agent", "--json"):
        companion = report(BIN, tmp_path, mode[2:], 1, "--previous-run", "prior", mode)
        assert stages(companion) == doc
        assert embedded(companion) == embedded(page)
        for name in ("review.json", "evidence.json", "previous.json", "report.json"):
            assert (companion.parent / name).read_bytes() == (page.parent / name).read_bytes()
    # The same directory without a trusted previous report only proves the current run.
    cmd = [BIN, "inspect", page.parent, "--all", "--answer=3", "--expect", doc["review_sha256"]]
    p = subprocess.run(cmd, capture_output=True, timeout=20)
    assert p.returncode == 1
    unverified = json.loads(p.stdout)
    assert unverified["checks"]["history"] == "UNVERIFIED"
    (item,) = unverified["focus"]["items"]
    assert item["current"] == row["current"]
    assert not {"change", "previous"} & item.keys()
    assert [(i["code"], i["change"]) for i in item["issues"]] == [("VALUE", "OBSERVED")]


def controls(page, base):
    """Damage only copies of the generated document. Keep all CSP script hashes intact."""
    html = page.read_text()
    legacy, count = re.subn(r',"answer3_zlib":"[^"]+"', "", html)
    assert count == 1
    (base / "legacy.html").write_text(legacy)
    broken = html.replace('"answer3_zlib":"', '"answer3_zlib":"!')
    (base / "broken.html").write_text(broken)
    for case in (
        "permuted",
        "ordinal",
        "metric",
        "relation",
        "injected",
        "token",
        "digest",
        "history",
    ):
        doc = stages(page)
        rows = doc["focus"]["items"]
        if case == "permuted":
            rows.reverse()
        elif case == "ordinal":
            rows[0]["sample"] = rows[1]["sample"]
        elif case == "metric":
            rows[0]["current"]["stages"]["model_input"]["numeric"]["max_abs"] = 0.5
        elif case == "relation":
            rows[0]["current"]["stages"]["model_input"]["numeric"]["relation"] = "OVER_TOLERANCE"
        elif case == "token":
            rows[0]["issues"][0]["field"] = "UNTRUSTED_METADATA"
        elif case == "injected":
            rows[0]["source_path"] = "/private/example"
        elif case == "digest":
            doc["review_sha256"] = "f" * 64
        else:
            rows[0]["previous"] = rows[0]["current"]
        packed = base64.b64encode(zlib.compress(json.dumps(doc).encode())).decode()
        altered, count = re.subn(r'"answer3_zlib":"[^"]+"', '"answer3_zlib":"' + packed + '"', html)
        assert count == 1
        (base / (case + ".html")).write_text(altered)


def prepare(binary, base):
    from test_protocol import Pair
    from v6_boundaries import CASES, HISTORY, fixture, known_answer

    base.mkdir(parents=True)
    (base / "binary.sha256").write_text(digest(binary) + "\n")
    group = base / "batch"
    p = fixture(group, list(CASES))
    p.runs["c"]["cases"].reverse()
    p.prepare()
    page = report(binary, group, "audit", 2)
    assert len(stages(page)["focus"]["items"]) == len(CASES) == 14
    controls(page, base)
    for key in ("R1", "R2", "R3"):
        path = base / key
        pair = fixture(path, [key])
        if key == "R2":
            assert known_answer(pair) == {"ref": 252, "cand": 252}
        report(binary, path, "audit", int(key == "R1"))
        if key in ("R1", "R2"):
            report(binary, path, "agent", int(key == "R1"), "--agent")
            assert not (path / "agent/evidence.json").exists()
    old = base / "history"
    fixture(old, list(HISTORY))
    report(binary, old, "rebuilt", 1, "--previous-run", "prior")
    report(binary, old, "agent", 1, "--previous-run", "prior", "--agent")
    report(binary, old, "saved", 1, "--previous", "rebuilt/previous.json")
    # A detached HTML can display the original record, but cannot verify the archive.
    (base / "detached.html").write_bytes((old / "rebuilt/index.html").read_bytes())
    for mode in ("input-only", "derived", "invalid-geometry"):
        direct = Pair(base / mode)
        if mode == "input-only":
            direct.policy["mode"] = "input"
        elif mode == "derived":
            direct.item()["geometry"]["evidence"] = "derived"
        else:
            direct.item()["geometry"]["pad_ltrb"] = [0, 0, 0, 1]
        direct.prepare()
        report(binary, direct.root, "audit", 0 if mode == "input-only" else 2)
    for key in ("resized", "letterbox"):
        direct = Pair(base / ("gap-" + key))
        path = direct.root / "c" / direct.item()["stages"][key]["file"]
        if key == "resized":
            direct.item()["stages"][key]["sha256"] = "0" * 64
        else:
            path.unlink()
        direct.prepare()
        report(binary, direct.root, "audit", 2)
    incomplete = base / "lost"
    trial = fixture(incomplete, ["R6"])
    del trial.item()["stages"]["model_input"]
    trial.prepare()
    report(binary, incomplete, "audit", 2, "--previous-run", "prior")
    many = base / "large"
    fixture(many, ["N1_pass"] * 95 + ["R5"])
    file = report(binary, many, "audit", 1)
    assert len(stages(file)["focus"]["items"]) == 96
    assert file.stat().st_size < 5 * 1024**2
    example = Path(__file__).resolve().parents[1] / "examples/y499.py"
    subprocess.run(
        [sys.executable, "-I", "-B", example, "--binary", binary, "--out", base / "y499"],
        check=True,
        timeout=120,
    )
    for name in ("fault", "fixed", "missing"):
        direct = stages(base / "y499" / ("report-" + name) / "index.html")
        checked = json.loads((base / "y499" / (name + ".json")).read_text())
        assert direct["focus"]["items"] == checked["focus"]["items"]
    for path in sorted(base.rglob("index.html")):
        if path in (base / "R1/agent/index.html", base / "R2/agent/index.html"):
            assert '"answer3_zlib":' not in path.read_text()
            assert '"answer2_zlib":' not in path.read_text()
            review = json.loads((path.parent / "review.json").read_bytes())
            assert review["report_sha256"] == digest(path.parent / "report.json")
            assert "evidence_sha256" not in review
            print(path.relative_to(base), path.stat().st_size, digest(path), "lightweight")
            continue
        doc = stages(path)
        assert doc["review_sha256"] == digest(path.parent / "review.json")
        print(
            path.relative_to(base),
            path.stat().st_size,
            digest(path),
            doc["decision"],
            doc["status"],
        )


def browse(binary, base, out):
    from playwright.sync_api import sync_playwright

    assert (base / "binary.sha256").read_text().strip() == digest(binary)
    out.mkdir(parents=True)
    requests, errors, checks = [], [], []
    with sync_playwright() as api:
        browser = api.chromium.launch(channel="chrome", args=["--disable-background-networking"])
        context = browser.new_context(offline=True)
        context.add_init_script("""window.writes=[];
            Object.defineProperty(navigator, 'clipboard', {value: {
              writeText:async value=>{if (window.deny) throw Error('denied'); writes.push(value)}
            }})""")
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "console", lambda m: errors.append(m.text) if m.type in ("error", "warning") else None
        )
        context.on(
            "request",
            lambda r: (
                requests.append(r.url)
                if not r.url.startswith(("file:", "blob:", "data:"))
                else None
            ),
        )
        loc = page.locator

        def size():
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("""[...document.querySelectorAll('.case-sheet, .stage-info, .rule-line, .case-table, .issue-line, .case-top, #share')].every(
              el => !el.offsetWidth || el.clientWidth + 1 >= el.scrollWidth)""")

        def show(relative):
            path = base / relative
            if path.is_dir():
                path = path / "index.html"
            page.goto(path.as_uri())
            loc("#facts").wait_for()
            size()
            return path

        def choose(number):
            b = loc(f'[data-number="{number}"]')
            b.press("Enter")
            assert b.evaluate("b=>b===document.activeElement")
            assert b.get_attribute("aria-pressed") == "true"
            assert f"样本 #{number}" in loc("#caseid").inner_text()
            size()

        def copy(button, deny=False):
            page.evaluate("flag=>window.deny=flag", deny)
            before = page.evaluate("writes.length")
            loc(button).press("Enter")
            loc("#share[open]").wait_for()
            text = loc("#share-text").input_value()
            assert text and all(
                word not in text
                for word in (
                    "item-00",
                    "bands-719",
                    "$(touch",
                    "data/",
                    "/Users/",
                    "/private/",
                    "producer",
                    "raw_zlib",
                    "model_input.npy",
                    str(base),
                    "region_count",
                    "row_mae",
                    "column_mae",
                )
            )
            assert page.evaluate("writes.length") == before
            assert loc("#confirm-copy").evaluate("b=>b===document.activeElement")
            page.keyboard.press("Enter")
            if deny:
                loc("#share-status").filter(has_text="手动复制").wait_for()
                assert page.evaluate("writes.length") == before
                assert loc("#share-text").evaluate(
                    "el=>el===document.activeElement && !el.selectionStart && el.selectionEnd===el.value.length"
                )
            else:
                loc("#share-status").filter(has_text="已复制").wait_for()
                assert page.evaluate("writes.at(-1)") == text
            size()
            page.keyboard.press("Escape")
            assert loc(button).evaluate("b=>b===document.activeElement")
            return text

        def table():
            return loc(".case-table tbody tr").evaluate_all("""rows=>Object.fromEntries(
                rows.map(r=>[r.cells[0].innerText, r.cells[r.cells.length-1].textContent]))""")

        def current(key):
            return loc(f'.case-body > .stage-panel [data-key="{key}"]')

        def shot(element, key):
            loc(element).screenshot(path=out / f"{width}-{key}.png")

        def from_engine(path, number, deny=False):
            row = next(r for r in stages(path)["focus"]["items"] if r["sample"] == number)
            assert json.loads(copy("#copy-case-v3", deny)) == row

        for width in (375, 768, 1280):
            page.set_viewport_size({"width": width, "height": 920})
            path = show("R1/audit")
            assert all(
                s in loc("#overview").inner_text()
                for s in ("执行 OK", "判定 DIFF", "HOLD", "EXIT 1")
            )
            row = table()
            assert row["首次数值超差"] == "未观察到" and row["首次规范冲突"] == "模型输入"
            assert row["输入规范 · 参考"] == row["输入规范 · 候选"] == "冲突 · RANGE"
            assert row["输入非零 / 超差元素"] == "0 / 0" and row["最大绝对差"] == "0"
            assert "逐值相等" in row["输入原位数值"] and row["最终输入"] == "DIFF"
            assert "两端不同" not in loc("#detail").inner_text()
            stage = current("model_input")
            stage.locator("summary").press("Enter")
            assert "值域 [0, 1]" in stage.inner_text() and stage.inner_text().count("值域冲突") == 2
            size()
            shot("#comparison", "r1")
            note = copy("#copy-case")
            assert note.count("RANGE") >= 2 and "最大绝对差  0" in note
            from_engine(path, 1, deny=True)
            loc(".case-top .seg button").last.press("Enter")
            assert json.loads(copy("#copy-case")) == embedded(path)["focus"]["items"][0]
            from_engine(path, 1)
            show("R2/audit")
            for text in (
                loc("#overview").inner_text(),
                copy("#copy-case"),
                copy("#copy-batch-note"),
            ):
                assert all(
                    s in text
                    for s in ("合成", "同端连续性", "跨阶段传播", "模型效果均未核", "PASS")
                )
            assert "已知答案" in loc("#next-step").inner_text()
            assert "SYNTHETIC_ONLY" in loc("#overview").inner_text()
            page.screenshot(path=out / f"{width}-r2.png")
            show("R3/audit")
            assert table()["样本判定"] == "PASS"
            text = current("resized").inner_text()
            assert all(s in text for s in ("可选跳过", "整批可比 0", "跳过 1", "数值指标未知"))
            assert "补齐" in loc("#next-step").inner_text()
            for text in (loc("#overview").inner_text(), copy("#copy-batch-note")):
                assert "resized · 整批可比 0 · 跳过 1" in text
            path = show("batch/audit")
            assert "1 个样本同时缺证" in loc(".overlap").inner_text()
            choose(4)
            assert table()["样本判定"] == "INCOMPLETE" and table()["最终输入"] == "PASS"
            assert "参考 decoded" in loc(".case-gap").inner_text()
            assert "必需缺失" in current("decoded").inner_text()
            page.keyboard.press("ArrowDown")
            assert "样本 #5" in loc("#caseid").inner_text()
            assert table()["首次数值超差"] == "解码后" and table()["最终输入"] == "PASS"
            assert "最大差 1 @ [0, 0, 0]" in current("decoded").inner_text()
            choose(6)
            assert table()["首次数值超差"] == "解码后" and table()["最终输入"] == "DIFF"
            assert "[0, 0, 0]" in current("decoded").inner_text()
            assert "[10, 0, 1]" in current("model_input").inner_text()
            assert "跨阶段传播" in copy("#copy-case")
            from_engine(path, 6)
            shot("#comparison", "r5")
            loc("#status").select_option("DIFF")
            assert loc("#sample option").count() == 8
            loc("#query").fill("#9")
            assert table()["样本判定"] == "INCOMPLETE" and table()["最终输入"] == "DIFF"
            from_engine(path, 9)
            loc("#query").fill("#999")
            assert loc("#copy-case-v3").is_hidden()
            loc("#clear").press("Enter")
            for n, why in [(10, "原件不符"), (11, "非有限值"), (12, "形状不同")]:
                choose(n)
                assert why in table()["输入原位数值"]
                assert table()["最大绝对差"] == table()["输入超差像素"] == "未知"
            choose(13)
            assert "非零但在容差内" in table()["输入原位数值"]
            assert table()["输入非零 / 超差元素"] == "1 / 0"
            choose(14)
            assert table()["首次超差位置"] == "[2, 0, 2]" and table()["峰值位置"] == "[0, 1, 2]"
            assert table()["输入非零 / 超差元素"] == "4 / 4" and table()["输入超差像素"] == "3"
            checks.append(
                [
                    width,
                    "R1–R5, required gap, overlap, invalid source, nonfinite, shape, boundary, ties, copy, filters, keyboard",
                ]
            )
            for mode in ("rebuilt", "saved"):
                path = show("history/" + mode)
                choose(5)
                assert "DIFF → DIFF" in loc("#casechange").inner_text()
                lines = loc(".issue-line").all_inner_texts()
                assert len(lines) == 2
                assert any("候选 · ABI" in line and "未再观察到" in line for line in lines)
                assert any("两端 · VALUE" in line and "新出现" in line for line in lines)
                assert "不证明修复有效" in loc(".issue-list").inner_text()
                note = copy("#copy-case")
                assert "未再观察到" in note and "新出现" in note
                if mode == "rebuilt":
                    assert "BGR" in note and "重算" in note
                else:
                    assert "仅引用同版旧报告" in note and "未知" in note and "未记录" in note
                    assert "BGR" not in note and "BGR" not in loc(".case-table").inner_text()
                from_engine(path, 5)
                loc(".previous-stages > summary").press("Enter")
                assert "语义不可比" in loc(".previous-stages").inner_text()
                shot("#comparison", "r6-" + mode)
                choose(1)
                assert "语义不可比" in table()["输入原位数值"]
                assert "逐值相等" in table()["输入原位数值"]
                assert "仍观察到" in loc(".issue-list").inner_text()
                choose(3)
                assert "[8, 4, 2]" in loc(".case-table").inner_text()
                assert "[10, 0, 1]" in loc(".case-table").inner_text()
                choose(4)
                if mode == "saved":
                    assert (
                        loc(".issue-line").count() == 1
                        and "仍观察到" in loc(".issue-line").inner_text()
                    )
                else:
                    assert loc(".issue-line").count() == 2
                    assert (
                        "类型" in loc(".issue-list").inner_text()
                        and "通道" in loc(".issue-list").inner_text()
                    )
            show("lost/audit")
            assert "不可核验" in loc(".issue-line").inner_text()
            assert "未再观察到" not in loc(".issue-line").inner_text()
            assert table()["最终输入"] == "INCOMPLETE" and table()["最大绝对差"] == "未知"
            path = show("permuted.html")
            choose(6)
            from_engine(path, 6)
            for case in ("R1", "R2"):
                page.goto((base / case / "agent/index.html").as_uri())
                loc("#overview .scope-limit").wait_for()
                assert (
                    "合成记录，仅限演示。同端连续性、跨阶段传播、模型效果均未核"
                    in loc("#overview .scope-limit").inner_text()
                )
                assert not loc("#copy-case-v3").count()
                if case == "R1":
                    assert "值域违规" in loc("#overview").inner_text()
                    assert "△ 有差异" not in loc("#overview").inner_text()
                    assert "逐值相等" in loc("body").inner_text()
                size()
            path = show("history/agent")
            assert stages(path) == stages(base / "history/rebuilt/index.html")
            from_engine(path, 1)
            checks.append([width, "legacy agent scope and recomputed issue history"])
            path = show("legacy.html")
            assert "answer/2" in loc(".legacy-note").inner_text()
            assert not loc("#copy-case-v3").count()
            choose(1)
            assert "未知" in table()["最大绝对差"]
            loc(".case-top .seg button").last.press("Enter")
            assert json.loads(copy("#copy-case")) == embedded(path)["focus"]["items"][0]
            path = show("large/audit")
            choose(96)
            from_engine(path, 96)
            show("detached.html")
            assert "网页未重读实物" in loc("#overview").inner_text()
            assert "未指定旧报告时只核本轮" in loc(".case-source").inner_text()
            checks.append(
                [
                    width,
                    "R6, recomputed and report-only, missing input, reordered projection, /2 only, 96 items",
                ]
            )
            show("input-only/audit")
            assert not loc(".valid-area").count()
            for key in ("decoded", "resized", "letterbox"):
                assert "范围外" in current(key).inner_text()
            for name, label in (("derived", "推导"), ("invalid-geometry", "自报")):
                show(name + "/audit")
                assert table()["样本判定"] == "INCOMPLETE"
                assert table()["最终输入"] == "PASS"
                assert "必需缺失" in current("letterbox").inner_text()
                assert "逐值相等" in current("letterbox").inner_text()
                area = loc(".valid-area").inner_text()
                assert "候选" + label in area and "有效区域 未知" in area
                assert "y [0, 4)" in area
            checks.append([width, "input-only, derived and invalid geometry, detached HTML"])
            for key in ("resized", "letterbox"):
                path = show("gap-" + key + "/audit")
                assert "有效区域 未知" in loc(".valid-area").inner_text()
                assert "双侧几何未知" in loc(".valid-area").inner_text()
                assert "逐值相等" in current("model_input").inner_text()
                loc("#steps button").filter(has_text="模型输入").press("Enter")
                assert "关联证据未核实" in loc(".measurements").inner_text()
                assert "候选 · 自报" not in loc(".measurements").inner_text()
                from_engine(path, 1)
            checks.append([width, "failed resize and canvas attachments keep geometry unknown"])
            path = show("y499/report-fault")
            assert table()["首次数值超差"] == "补边后" and table()["首次规范冲突"] == "缩放后"
            assert table()["输入超差像素"] == "640" and table()["峰值位置"] == "[320, 499, 0]"
            assert "本次端侧自报" in loc(".case-table").inner_text()
            loc("#steps button").filter(has_text="模型输入").press("Enter")
            assert "行 MAE" in loc(".axis").first.inner_text()
            assert "y = 499" in loc(".axis").first.inner_text()
            assert "列 MAE" in loc(".axis").last.inner_text()
            for word in (
                "最终输入 DIFF",
                "640 × 360",
                "640 × 359",
                "y [140, 500)",
                "y [140, 499)",
                "自报",
                "策略目标",
            ):
                assert word in loc(".stage-context").inner_text(), word
            from_engine(path, 1)
            shot("#inspect", "y499")
            show("y499/report-fixed")
            assert table()["最终输入"] == "PASS"
            changes = loc(".issue-line").all_inner_texts()
            assert changes and all("未再观察到" in t for t in changes)
            assert loc(".case-body > .stage-panel .stage-record").count() == 4
            show("y499/report-missing")
            assert "候选 model_input" in loc(".case-gap").inner_text()
            assert table()["最终输入"] == "INCOMPLETE" and table()["最大绝对差"] == "未知"
            checks.append(
                [
                    width,
                    "y499 MAE, source and self-reported geometry, input, fixed and missing evidence",
                ]
            )
        width = 640
        page.set_viewport_size({"width": width, "height": 600})
        show("history/rebuilt")
        page.evaluate("document.documentElement.style.zoom = 2")
        current("model_input").locator("summary").press("Enter")
        size()
        shot("#comparison", "zoom200")
        checks.append(["200%", "640px viewport, details and navigation"])
        for case in (
            "ordinal",
            "metric",
            "relation",
            "digest",
            "injected",
            "token",
            "history",
            "broken",
        ):
            page.goto((base / (case + ".html")).as_uri())
            loc("#overview .warning").wait_for()
            assert not loc("#copy-case-v3").count() and loc("#facts").is_hidden()
            assert loc("#download").is_disabled()
            checks.append([case, "blocked"])
        offline = context.new_page()
        offline.add_init_script(
            "Object.defineProperty(window,'DecompressionStream',{value:undefined})"
        )
        offline.goto((base / "batch/audit/index.html").as_uri())
        offline.locator("#overview .warning").filter(has_text="无法解压报告").wait_for()
        assert offline.locator("#download").is_disabled()
        assert not offline.locator("#copy-case-v3").count()
        checks.append(["DecompressionStream unavailable", "blocked with JSON recovery"])
        data = {
            "binary_sha256": digest(binary),
            "browser": browser.version,
            "offline": True,
            "errors": errors,
            "external_requests": requests,
            "checks": checks,
        }
        browser.close()
    (out / "browser.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(data, ensure_ascii=False))
    assert not requests and not errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--prepare-only", action="store_true")
    group.add_argument("--prepared", type=Path)
    args = parser.parse_args()
    target = args.binary.resolve(strict=True)
    root = args.out.resolve()
    prepared = args.prepared.resolve(strict=True) if args.prepared else root / "cases"
    if not args.prepared:
        prepare(target, prepared)
    if not args.prepare_only:
        browse(target, prepared, root / "screens")
