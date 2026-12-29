"""Render real offline reports. Optional interactive check with a locally installed Chrome.

Run this file with --binary and a new --out directory in an environment containing
the test dependencies, Playwright and Chrome. Use --prepare-only to separate the
Python fixtures from the optional browser runtime, then --prepared WORKSPACE.
"""

import argparse
import base64
import hashlib
import json
import re
import shlex
import subprocess
import zlib
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def embedded(page):
    html = page.read_text()
    parts = re.search(r'<script id="payload" type="application/json">(.*?)</script>', html, re.S)
    (view,) = json.loads(parts[1])
    return json.loads(zlib.decompress(base64.b64decode(view["answer2_zlib"], validate=True)))


def produce(binary, batch, out, command, *history):
    proc = subprocess.run(
        [binary, command, *history, "--batch", batch, "-o", out], capture_output=True, timeout=30
    )
    assert proc.returncode == 2, proc
    assert (out / "index.html").is_file()
    page = out / "index.html"
    answer = embedded(page)
    assert answer["review_sha256"] == digest(out / "review.json")
    assert answer["evidence_sha256"] == digest(out / "evidence.json")
    assert answer["report_sha256"] == digest(out / "report.json")
    other = ["--previous", out / "previous.json"] if history else []
    verification = subprocess.run(
        [
            binary,
            "inspect",
            out,
            "--answer=2",
            "--all",
            "--expect",
            answer["review_sha256"],
            *other,
        ],
        capture_output=True,
        timeout=30,
    )
    assert verification.returncode == 2 and len(verification.stdout.splitlines()) == 1
    observed = json.loads(verification.stdout)
    assert observed["read_status"] == "OK" and observed["expectation"] == "MATCH"
    for key in ("summary", "focus", "mode", "scope", "decision", "review_sha256", "status"):
        assert observed[key] == answer[key]
    assert observed["checks"]["history"] == answer["checks"]["history"]
    return answer


def reports(binary, base):
    from test_v55_guide import mixed_batch

    batch = mixed_batch(base / "只读 ' $(touch EXECUTED) 记录")
    original = {p: digest(p) for p in batch.rglob("*") if p.is_file()}
    plain = produce(binary, batch, base / "plain", "compare")
    assert plain["checks"]["history"] == "NONE"
    assert all("previous" not in row and "change" not in row for row in plain["focus"]["items"])
    recovered = produce(
        binary, batch, base / "rebuilt", "recheck", "--previous-run", batch / "previous"
    )
    assert recovered["checks"]["history"] == "RECOMPUTED"
    saved = produce(
        binary, batch, base / "saved", "recheck", "--previous", base / "rebuilt/previous.json"
    )
    assert saved["checks"]["history"] == "REPORT_ONLY"
    for result, expected in [(recovered, "BGR"), (saved, "UNKNOWN")]:
        assert "private-local" not in json.dumps(result)
        assert result["focus"]["returned"] == 5 and result["focus"]["remaining"] == 0
        one, two, three, four, five = result["focus"]["items"]
        assert one["change"] == "resolved"
        fields = [d for d in one["contracts"] if d["field"] == "channels"]
        assert len(fields) == 1 and fields[0]["current"] == fields[0]["expected"] == "RGB"
        assert fields[0]["previous"] == expected
        assert two["current"]["model_input"]["nonzero_elements"] == 2
        assert two["current"]["model_input"]["over_tolerance_elements"] == 1
        assert three["current"]["final_input"] == "PASS"
        assert three["gaps"] == [{"stage": "decoded", "side": "cand", "reason": "NOT_DECLARED"}]
        assert four["change"] == "persistent"
        assert five["current"]["model_input"]["max_abs"] == 2**-20
    assert original == {p: digest(p) for p in batch.rglob("*") if p.is_file()}


def test_web_projection_roundtrip_without_source_paths(tmp_path):
    from test_protocol import BIN

    reports(BIN, tmp_path)
    text = (tmp_path / "rebuilt/index.html").read_text()
    assert str(tmp_path) not in text and "touch EXECUTED" not in text
    assert "复制本例结论" in text and "复制整批结论" in text
    assert "connect-src 'none'" in text and "default-src 'none'" in text


def prepare(binary, base):
    base.mkdir(parents=True)
    reports(binary, base)
    # An authorized, complete reference report is required for recheck templates.
    batch = next(base.glob("只读*"))
    opts = [
        "--suite",
        batch / "suite.json",
        "--policy",
        batch / "policy.json",
        "--originals",
        batch / "originals",
        "--ref",
        batch / "reference",
        "--cand",
        batch / "previous",
    ]
    proc = subprocess.run(
        [binary, "compare", *opts, "-o", base / "first"], capture_output=True, timeout=30
    )
    assert proc.returncode == 1, proc
    proc = subprocess.run(
        [binary, "demo", "--preview", "local", "-o", base / "demo"], capture_output=True, timeout=90
    )
    assert proc.returncode == 0, proc
    # Corrupt an ordinal in a copied view, never edit the authentic result.
    page = base / "rebuilt/index.html"
    html = page.read_text()
    doc = embedded(page)
    doc["focus"]["items"][0]["sample"] = 2
    changed = base64.b64encode(zlib.compress(json.dumps(doc).encode())).decode()
    bad, replaced = re.subn(r'"answer2_zlib":"[^"]+"', '"answer2_zlib":"' + changed + '"', html)
    assert replaced == 1
    (base / "inconsistent.html").write_text(bad)
    (base / "binary.sha256").write_text(digest(binary) + "\n")


def browse(base, out, binary):
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True)
    assert (base / "binary.sha256").read_text().strip() == digest(binary)
    errors, requests, completed = [], [], []
    with sync_playwright() as api:
        browser = api.chromium.launch(channel="chrome", args=["--disable-background-networking"])
        version = browser.version
        context = browser.new_context(offline=True)
        context.add_init_script("""Object.defineProperty(navigator, 'clipboard', {value: {
           writeText: async text=>{if(window.deny) throw Error('denied'); window.copied=text}
        }})""")
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "console",
            lambda evt: errors.append(evt.text) if evt.type in ("error", "warning") else None,
        )
        page.on(
            "request",
            lambda req: (
                requests.append(req.url)
                if not req.url.startswith(("file:", "data:", "blob:"))
                else None
            ),
        )
        loc = page.locator

        def size():
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("""[...document.querySelectorAll('button')].every(b => {
              const s = getComputedStyle(b);
              return !b.offsetWidth || s.color !== s.backgroundColor
            })""")

        def open_report(folder):
            page.goto((base / folder / "index.html").as_uri())
            loc("#facts").wait_for()
            size()

        def select(n):
            button = loc(f'[data-number="{n}"]')
            button.press("Enter")
            assert button.get_attribute("aria-pressed") == "true"
            assert f"样本 #{n}" in loc("#caseid").inner_text()
            assert button.evaluate("b=>b===document.activeElement")
            size()

        def copy(button, deny=False):
            page.evaluate("flag=>{window.deny=flag}", deny)
            loc(button).press("Enter")
            text = loc("#share-text").input_value()
            assert text and all(
                mark not in text for mark in ("private-local-", str(base), "EXECUTED", "只读 '")
            )
            loc("#confirm-copy").press("Enter")
            if deny:
                loc("#share-status").filter(has_text="手动复制").wait_for()
                assert loc("#share-text").evaluate(
                    "n=>n.selectionStart===0 && n.selectionEnd===n.value.length"
                )
            else:
                loc("#share-status").filter(has_text="已复制").wait_for()
                assert text == page.evaluate("window.copied")
            assert loc("#share").evaluate("n=>n.scrollWidth<=n.clientWidth")
            loc("#close-share").press("Enter")
            return text

        for width in (375, 768, 1280):
            page.set_viewport_size({"width": width, "height": 920})
            for mode in ("rebuilt", "saved"):
                open_report(mode)
                assert "HOLD" in loc("#overview").inner_text()
                assert "未声明" in loc(".case-gap").inner_text()
                assert "候选 decoded" in loc(".case-gap").inner_text()
                assert "#3" in loc("#caseid").inner_text()
                page.screenshot(path=out / f"{width}-{mode}-overview.png")
                select(1)
                detail = loc("#comparison").inner_text()
                note = copy("#copy-case", deny=True)
                for text in (detail, note):
                    assert "通道" in text and "RGB" in text and "0 / 0" in text
                    if mode == "rebuilt":
                        assert "BGR" in text and "重算" in text
                    else:
                        assert "BGR" not in text and "未知" in text and "未记录" in text
                loc("#comparison").screenshot(path=out / f"{width}-{mode}-one.png")
                select(2)
                details = copy("#copy-case")
                assert "2 / 1" in details and "[2, 3, 0]" in details and "0.125" in details
                loc("#comparison .seg button").last.press("Enter")
                assert (
                    json.loads(copy("#copy-case"))
                    == embedded(base / mode / "index.html")["focus"]["items"][1]
                )
                select(3)
                assert "未声明" in copy("#copy-case")
                assert "PASS" in loc(".case-table").inner_text()
                select(4)
                assert "0.375" in copy("#copy-case") and "0.0625" in loc(".case-table").inner_text()
                select(5)
                assert "1 / 0" in loc(".case-table").inner_text()
                batch = copy("#copy-batch-note", deny=True)
                assert "INCOMPLETE" in batch and "#2" in batch and "#3" in batch
                assert not loc("#copy-command").count()
                loc("#query").fill("#999")
                loc("#empty").wait_for()
                loc("#clear").press("Enter")
                loc("#facts").wait_for()
                for change, number in (("resolved", 1), ("unverified", 3), ("persistent", 4)):
                    tag = loc("#history button." + change)
                    tag.press("Enter")
                    assert tag.get_attribute("aria-pressed") == "true"
                    assert loc("#sample option").count() == loc(".case-nav button").count() == 1
                    assert f"样本 #{number}" in loc("#caseid").inner_text()
                    tag.press("Enter")
                    assert loc("#sample option").count() == loc(".case-nav button").count() == 5
                select(3)
                page.keyboard.press("ArrowDown")
                assert "样本 #4" in loc("#caseid").inner_text()
                page.keyboard.press("ArrowUp")
                assert "样本 #3" in loc("#caseid").inner_text()
                loc("#query").fill("#5")
                assert "样本 #5" in loc("#caseid").inner_text()
                size()
                completed.append(
                    [width, mode, "5 samples, JSON, keyboard, filters, clipboard, recovery"]
                )

            open_report("plain")
            assert loc("#history").is_hidden() and "上次" not in loc(".case-table").inner_text()
            open_report("first")
            loc("#copy-command").press("Enter")
            values = [
                "-旧 ' $(touch EXECUTED)",
                "有 空格",
                "策略",
                "参考",
                "候选",
                "-PNG",
                "新 输出",
            ]
            for idx, value in enumerate(values):
                loc("#command-paths input").nth(idx).fill(value)
            args = shlex.split(loc("#share-text").input_value())
            assert args[0:2] == ["pixelaudit", "recheck"]
            assert args[3::2] == ["./" + s if s.startswith("-") else s for s in values]
            loc("#command-paths input").first.fill("")
            assert loc("#confirm-copy").is_disabled() and not loc("#share-text").input_value()
            loc("#close-share").press("Enter")
            assert not (base / "EXECUTED").exists()
            page.goto((base / "inconsistent.html").as_uri())
            loc("#overview .warning").wait_for()
            assert loc("#copy-case").count() == 0 and loc("#facts").is_hidden()
            open_report("demo")
            assert loc("#scenes button").count() == 5
            for idx in range(5):
                loc("#scenes button").nth(idx).press("Enter")
                loc("#facts").wait_for()
                size()
            loc("#scenes button").first.press("Enter")
            loc("#steps button").filter(has_text="模型输入").press("Enter")
            loc('button[data-key="abs"]').press("Enter")
            heatmap = loc(".frame canvas")
            heatmap.scroll_into_view_if_needed()
            area = heatmap.bounding_box()
            x, y = loc(".readouts input").all()
            # Move off the initial row first. Click the bright cell, using
            # physical pointer events and the displayed, pooled pixel grid.
            page.mouse.click(area["x"] + 4, area["y"] + 5)
            assert y.input_value() != "499"
            peak = heatmap.evaluate("""canvas => {
              const {width:w, height:h} = canvas;
              const pixels = canvas.getContext("2d").getImageData(0, 0, w, h).data;
              let brightest = 0;
              for (let i=4; i<pixels.length; i+=4)
                if (pixels[i] > pixels[brightest]) brightest = i;
              return [brightest/4 % w, Math.floor(brightest/(4*w)), pixels[brightest]]
            }""")
            assert peak[2] == 255
            # Chrome rounds a half-pixel edge upward. Python round() ties to even.
            page.mouse.click(
                int(area["x"] + 0.5) + peak[0] + 0.5,
                int(area["y"] + 0.5) + peak[1] + 0.5,
            )
            assert (x.input_value(), y.input_value()) == ("320", "499")
            assert "y = 499" in loc(".cursor-mae").get_attribute("title")
            loc("#inspect").screenshot(path=out / f"{width}-demo-row.png")
            completed.append(
                [width, "plain, command, corrupt payload, 5 demo views, row 499 click"]
            )
        browser.close()
    data = {
        "browser": version,
        "binary_sha256": digest(binary),
        "offline": True,
        "external_requests": requests,
        "errors": errors,
        "checks": completed,
    }
    (out / "browser.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(data, ensure_ascii=False))
    assert not errors and not requests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--prepare-only", action="store_true")
    group.add_argument("--prepared", type=Path)
    args = parser.parse_args()
    base = args.prepared or args.out.resolve() / "cases"
    if not args.prepared:
        prepare(args.binary.resolve(strict=True), base)
    if not args.prepare_only:
        browse(
            base.resolve(strict=True),
            args.out.resolve() / "screens",
            args.binary.resolve(strict=True),
        )
