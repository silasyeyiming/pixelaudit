"""Verify this one-chart example before retaining any evidence. No network access."""

import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import sys
import zipfile
import zlib
from decimal import Decimal
from pathlib import Path

LIMIT = 8 << 20
STAGES = ("decoded", "resized", "letterbox", "model_input")
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}")
HASH = re.compile(r"[0-9a-f]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("unverified CI evidence")


def member(path):
    require(not path.parent.is_symlink() and not path.is_symlink() and path.is_file())
    require(path.stat().st_size <= LIMIT and path.stat().st_nlink == 1)
    return path.read_bytes()


def fingerprint(path):
    require(not path.parent.is_symlink() and not path.is_symlink() and path.is_file())
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def decode(raw):
    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs))
        return value

    def reject(_):
        raise ValueError("invalid numeric value")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject)


def keys(value, names):
    require(isinstance(value, dict) and value.keys() == set(names.split()))


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def identical(left, right):
    """Python comparisons equate booleans and numbers. JSON must preserve both."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def vector(value, length):
    return (
        isinstance(value, list)
        and len(value) == length
        and all(type(n) is int and n >= 0 for n in value)
    )


def check_report(r, verdict, sample, ref, policy):
    # CI artifacts contain only protocol fields from an observed comparison.
    keys(
        r,
        "schema mode scope engine_version policy ref_producer cand_producer policy_sha256 "
        "suite_sha256 ref_sha256 cand_sha256 ref_id cand_id status exit_code errors cases",
    )
    keys(policy, "schema policy_id mode target_wh atol rtol")
    diff = verdict == "DIFF"
    require(
        type(r["schema"]) is int
        and r["schema"] == 1
        and r["scope"] == "captured"
        and TOKEN.fullmatch(r["engine_version"])
        and r["mode"] == policy["mode"]
        and identical(r["policy"], policy)
        and policy["policy_id"] == "strict-" + r["mode"]
        and type(policy["schema"]) is int
        and policy["schema"] == 1
        and number(policy["rtol"])
        and policy["atol"] == 1e-6
        and policy["rtol"] == 0
        and policy["target_wh"] == sample["wh"]
        and vector(sample["wh"], 2)
        and r["status"] == verdict
        and type(r["exit_code"]) is int
        and r["exit_code"] == int(diff)
        and r["errors"] == []
        and r["ref_id"] == ref["run_id"]
        and TOKEN.fullmatch(r["ref_id"])
        and r["ref_producer"] == ref["producer"]
        and len(r["cases"]) == 1
        and HASH.fullmatch(r["cand_sha256"])
    )
    for producer in (r["ref_producer"], r["cand_producer"]):
        keys(producer, "name version kind platform entry model_family libraries settings")
        for key, value in producer.items():
            if key in ("libraries", "settings"):
                require(
                    isinstance(value, list)
                    and all(re.fullmatch(r"[a-zA-Z0-9._+-]+=[a-zA-Z0-9._,+-]+", v) for v in value)
                )
            else:
                require(TOKEN.fullmatch(value))
    case = r["cases"][0]
    keys(
        case,
        "id status first_diff last_match_before final_input stages errors ref_geometry cand_geometry",
    )
    require(
        case["id"] == sample["id"]
        and TOKEN.fullmatch(case["id"])
        and case["status"] == case["final_input"] == verdict
        and case["errors"] == []
        and case["first_diff"] == ("model_input" if diff else None)
        and case["last_match_before"] == ("letterbox" if diff and r["mode"] == "full" else None)
        and set(case["stages"]) == set(STAGES)
    )
    for geometry in (case["ref_geometry"], case["cand_geometry"]):
        if geometry is not None:
            keys(geometry, "resized_wh pad_ltrb evidence")
            require(
                geometry["evidence"] == "observed"
                and vector(geometry["resized_wh"], 2)
                and vector(geometry["pad_ltrb"], 4)
            )
    for name, stage in case["stages"].items():
        keys(stage, "status codes ref_codes cand_codes metrics ref_shape cand_shape")
        status = verdict if name == "model_input" else ("SKIP" if r["mode"] == "input" else "PASS")
        require(
            stage["status"] == status
            and stage["codes"] == (["VALUE"] if status == "DIFF" else [])
            and stage["ref_codes"] == stage["cand_codes"] == []
        )
        metrics = stage["metrics"]
        if status == "SKIP":
            require(metrics is None and stage["ref_shape"] is None and stage["cand_shape"] is None)
            continue
        keys(metrics, "different_elements different_pixels max_abs mean_abs max_at_xyc")
        shape = ref["cases"][0]["stages"][name]["shape"]
        w, h = sample["wh"]
        expected = [1, 3, h, w] if name == "model_input" else [h, w, 3]
        require(
            all(
                identical(value, expected)
                for value in (stage["ref_shape"], stage["cand_shape"], shape)
            )
        )
        require(all(number(v) for k, v in metrics.items() if k != "max_at_xyc"))
        require(
            0 <= metrics["mean_abs"] <= metrics["max_abs"] <= (1 if name == "model_input" else 255)
        )
        pixels, elements = metrics["different_pixels"], metrics["different_elements"]
        require(
            type(pixels) is type(elements) is int
            and 0 <= pixels <= w * h
            and pixels <= elements <= 3 * pixels
        )
        require((pixels > 0) == (status == "DIFF"))
        if metrics["max_abs"]:
            require(vector(metrics["max_at_xyc"], 3))
            x, y, c = metrics["max_at_xyc"]
            require(x < w and y < h and c < 3)
        else:
            require(metrics["max_at_xyc"] is None and pixels == 0)


def check_spatial(stage, metrics, wh):
    """Allow only one finite mean per row or column, never a nested pixel array."""
    keys(stage, "p999_abs row_mae column_mae region_count regions")
    width, height = wh
    peak = metrics["max_abs"]
    require(number(stage["p999_abs"]) and 0 <= stage["p999_abs"] <= peak)
    for values, size in [(stage["row_mae"], height), (stage["column_mae"], width)]:
        require(isinstance(values, list) and len(values) == size)
        require(all(number(v) and 0 <= v <= peak for v in values))
        # The two accumulation orders can differ in the last few FP64 bits.
        require(math.isclose(math.fsum(values) / size, metrics["mean_abs"], rel_tol=1e-9))
    count, regions = stage["region_count"], stage["regions"]
    pixels = metrics["different_pixels"]
    require(type(count) is int and 0 <= count <= pixels and bool(count) == bool(pixels))
    require(isinstance(regions, list) and len(regions) == min(count, 8))
    for region in regions:
        keys(region, "bbox_xyxy different_pixels different_elements max_abs max_at_xyc")
        require(vector(region["bbox_xyxy"], 4) and vector(region["max_at_xyc"], 3))
        x0, y0, x1, y1 = region["bbox_xyxy"]
        x, y, c = region["max_at_xyc"]
        require(x0 <= x < x1 <= width and y0 <= y < y1 <= height and c < 3)
        require(number(region["max_abs"]) and 0 < region["max_abs"] <= peak)
        n, m = region["different_pixels"], region["different_elements"]
        require(type(n) is type(m) is int and 0 < n <= (x1 - x0) * (y1 - y0) and n <= m <= 3 * n)
    if regions:
        require(regions[0]["max_abs"] == peak)
        for field in ("different_pixels", "different_elements"):
            total = sum(row[field] for row in regions)
            require(total == metrics[field] if count <= 8 else total < metrics[field])


def environment(report):
    def settings(producer):
        result = {name: producer[name] for name in ("platform", "version", "model_family")}
        for name, prefix in (("settings", ""), ("libraries", "libraries.")):
            for value in producer[name]:
                k, v = value.split("=", 1)
                result[prefix + k] = v
        return result

    ref, cand = settings(report["ref_producer"]), settings(report["cand_producer"])
    return [
        f"{k}={ref.get(k, '∅')} -> {cand.get(k, '∅')}"
        for k in sorted(ref.keys() | cand.keys())
        if ref.get(k) != cand.get(k)
    ]


def check_axis(axis, values):
    """Recompute the max-pooled histogram for the safe HTML view."""
    length, peak = len(values), max(values)
    bars = [0] * min(length, 96)
    if peak:
        for index, value in enumerate(values):
            i = index * len(bars) // length
            bars[i] = max(bars[i], math.ceil(value / peak * 255))
    require(identical(axis, dict(len=length, index=values.index(peak), max=peak, bars=bars)))


def check_first(first, profile, wh):
    """Reject first positions contradicted by the independent spatial analysis."""
    require(vector(first, 3))
    x, y, c = first
    require(x < wh[0] and y < wh[1] and c < 3)
    require(profile["row_mae"][y] > 0 and profile["column_mae"][x] > 0)
    regions = profile["regions"]
    possible = False
    for region in regions:
        x0, y0, x1, y1 = region["bbox_xyxy"]
        require(y <= y0)
        if y == y0:
            # At least one pixel is on this first row. If the other rows
            # cannot hold all remaining pixels, tighten the bound on its x.
            n = region["different_pixels"]
            on_row = max(1, n - (y1 - y0 - 1) * (x1 - x0))
            require(x <= x1 - on_row)
            possible |= x0 <= x < x1
    # Truncated profiles may omit the first connected component.
    require(possible or profile["region_count"] > len(regions))


def chart_checks(case, report_sha256):
    # This fixture has one matched record on each side, no extra or failed
    # attachments. Reconstruct both disclosures independently of the page.
    sides = {"ref": {}, "cand": {}}
    stages, checks = {}, {}
    declared = 0
    for name, stage in case["stages"].items():
        pair = {}
        for side in sides:
            present = stage[side + "_shape"] is not None
            declared += int(present)
            sides[side][name] = dict(
                declared=int(present),
                verified=int(present),
                failed=0,
                unchecked=0,
                absent=int(not present),
                reasons={} if present else {"NOT_DECLARED": 1},
            )
            pair[side] = (
                dict(state="VERIFIED", reason=None)
                if present
                else dict(state="ABSENT", reason="NOT_DECLARED")
            )
        stages[name] = pair
        m = stage["metrics"]
        numeric = "SKIP"
        if m is not None:
            numeric = (
                "DIFF"
                if m["different_elements"]
                else ("WITHIN_TOLERANCE" if m["max_abs"] else "EQUAL")
            )
        empty = dict(ref=[], cand=[], pair=[])
        checks[name] = dict(**pair, numeric=numeric, contract=empty, evidence=empty)
    absent = 2 * len(STAGES) - declared
    summary = dict(
        declared=declared,
        verified=declared,
        failed=0,
        unchecked=0,
        absent=absent,
        reasons={"NOT_DECLARED": absent} if absent else {},
        by_side=sides,
    )
    doc = dict(
        format="pixelaudit.attachments/1",
        report_sha256=report_sha256,
        summary=summary,
        cases=[dict(sample=1, stages=stages)],
        outside_suite=[],
    )
    raw = (
        json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    )
    return summary, digest(raw), checks


def check_handoff(view, report, analysis, changes, change_digest):
    """Rebuild only the allowed disclosure for this single-chart workflow.

    A second rendering of the report must not provide an unchecked channel
    for strings, extra arrays, or an independent claim about a build.
    """
    case = report["cases"][0]
    different = case["status"] == "DIFF"
    only_input = report["mode"] == "input"
    if different:
        step = (
            "核对两端实际送模张量。需定位时补采同源中间阶段。"
            if only_input
            else "对照画布与实际送模张量，检查布局、通道和归一化。"
        )
    elif only_input:
        step = "仅核验模型输入。需要核验前序步骤时补采完整记录。"
    else:
        step = "保存原件、策略和参考记录，供同条件复验。"
    require(view["case_steps"] == [step])
    expected = dict(
        format="pixelaudit.agent/1",
        command="recheck" if changes else "compare",
        scope=report["scope"],
        scope_note="首差是最早有证据的差异，不能单独证明根因或哪端正确。跳过的阶段未判定。",
        status=report["status"],
        exit_code=report["exit_code"],
        redacted=True,
        build_bound=True,
        next_step=step
        if different or only_input
        else "保存正式报告、套件、策略和参考记录，供同条件复验。",
        mode=report["mode"],
        report_sha256=analysis["report_sha256"],
        summary=analysis["summary"],
        skipped={k: int(d["status"] == "SKIP") for k, d in case["stages"].items()},
        cases=[],
        errors=[],
        omitted_cases=0,
    )
    for field in ("target_wh", "atol", "rtol"):
        expected[field] = report["policy"][field]
    summary, sha, checks = chart_checks(case, analysis["report_sha256"])
    expected.update(
        attachments=summary,
        attachments_sha256=sha,
        error_counts={"VALUE": 1} if different else {},
    )
    item = {k: v for k, v in case.items() if k != "id"}
    item.update(sample=1, next_step=step, focus={}, checks=checks)
    if different:
        key = case["id"]
        profile = analysis["cases"][key]["model_input"]
        location = dict(
            first_at_xyc=view["preview"]["items"][key + "/model_input"]["first"],
            region_count=profile["region_count"],
            peak_region=profile["regions"][0],
        )
        item["focus"]["model_input"] = location
        expected["cases"].append(item)
    if changes:
        expected["changes"] = {
            k: int(changes["cases"][0]["change"] == k)
            for k in ("resolved", "persistent", "new", "unchanged", "unverified")
        }
        expected.update(
            environment_change_count=len(changes["environment_changes"]),
            previous_sha256=changes["previous_sha256"],
            current_sha256=changes["current_sha256"],
            changes_sha256=change_digest,
        )
        item["change"] = changes["cases"][0]["change"]
    selection = dict(selected_sample=1, omitted_cases=0, cases=[item])
    require(identical(view["handoffs"], [selection]))
    # Distinguish true from 1 and false from 0, including nested values.
    require(identical(view["agent"], expected))


def checked_template(prefix, report):
    """Verify both static summaries against this example's checked one-chart result.

    check_report enforces a captured, schema-1 input/full run with valid
    attachments and no side violations. The only possible difference is
    VALUE at model_input. Never copy summary fields from the HTML payload.
    """
    m = report["cases"][0]["stages"]["model_input"]["metrics"]
    pixels, peak, at = m["different_pixels"], m["max_abs"], m["max_at_xyc"]
    if pixels:
        zh, en = "数值超差", "Values over tolerance"
    elif peak:
        zh, en = "数值不同，在容差内", "Different, within tolerance"
    else:
        zh, en = "数值完全相同", "Exactly equal"
    # The CLI prints a shortest round-tripping decimal without exponent
    # notation. Expand small residuals and omit the fractional zero on 0/1.
    value = format(Decimal(str(peak)), "f") if peak else "0"
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    if at is not None:
        value += f" @ [{at[0]},{at[1]},{at[2]}]"
    skipped = report["mode"] == "input"
    zh_skip = "未核上游阶段 · " if skipped else ""
    en_skip = "Upstream stages unchecked · " if skipped else ""
    summary = (
        f"<strong>{report['status']} / {report['exit_code']}</strong>"
        f'<p lang="zh-CN">#1 模型输入 · {zh} · 超差像素 {pixels} · 最大绝对差 {value}'
        f" · 参考端符合输入规则 · 候选端符合输入规则 · {zh_skip}模型效果未测</p>"
        f'<p lang="en">#1 Model input · {en} · Pixels over tolerance {pixels}'
        f" · Max absolute error {value} · Reference compliant · Candidate compliant"
        f" · {en_skip}Model effects untested</p>"
    ).encode()
    before = (
        b'<noscript><style>header,main,dialog{display:none}</style><article class="wrap panel">\n'
        b"<h1>PixelAudit</h1>"
    )
    after = (
        '\n<p lang="zh-CN">这里只显示首份报告的摘要。启用本地 JavaScript 查看明细，或读取配套 JSON。</p>\n'
        '<p lang="en">Summary of the first report. Enable local JavaScript for details '
        "or read the companion JSON.</p>\n</article></noscript>\n"
    ).encode()
    require(len(re.findall(rb"</?noscript\b", prefix, re.I)) == 2)
    require(prefix.endswith(before + summary + after))
    # Compare all static bytes, including the wrapper, instructions and CSP.
    # Neither this normalized copy nor the summary replaces archived bytes.
    return prefix[: -len(summary + after)] + after


def check_view(files, folder, report, job, changes):
    raw = files[folder + "/report.json"]
    analysis = decode(files[folder + "/analysis.json"])
    keys(analysis, "format report_sha256 summary cases")
    require(
        analysis["format"] == "pixelaudit.analysis/1" and analysis["report_sha256"] == digest(raw)
    )
    different = int(report["status"] == "DIFF")
    require(
        isinstance(analysis["summary"], dict)
        and all(type(v) is int for v in analysis["summary"].values())
    )
    require(
        analysis["summary"]
        == dict(
            total=1,
            passed=1 - different,
            incomplete=0,
            confirmed_diff=different,
            input_diff=different,
            incomplete_with_diff=0,
        )
    )
    key = report["cases"][0]["id"]
    require(set(analysis["cases"]) == {key})
    stages = analysis["cases"][key]
    require(set(stages) == ({"model_input"} if report["mode"] == "input" else set(STAGES)))
    wh = report["policy"]["target_wh"]
    for name, stage in stages.items():
        check_spatial(stage, report["cases"][0]["stages"][name]["metrics"], wh)
    prefix, rest = files[folder + "/index.html"].split(
        b'<script id="payload" type="application/json">'
    )
    encoded, suffix = rest.split(b"</script>", 1)
    (view,) = decode(encoded)
    keys(
        view,
        "job changes preview environment agent case_steps handoffs "
        + ("raw" if "raw" in view else "raw_zlib"),
    )
    require(identical(view["job"], job) and identical(view["changes"], changes))
    preview = view["preview"]
    keys(preview, "local focus omitted budget used context items")
    # A peak below tolerance still has MAE data, but no first failing pixel.
    peak = report["cases"][0]["stages"]["model_input"]["metrics"]["max_at_xyc"]
    require(
        preview["local"] is False
        and preview["used"] == preview["omitted"] == 0
        and preview["focus"] is None
        and type(preview["budget"]) is int
        and set(preview["context"]) == {key}
        and set(preview["items"]) == ({key + "/model_input"} if peak is not None else set())
    )
    # Derive the full metadata independently of the two HTML documents.
    require(view["environment"] == environment(report))
    declared = {}
    for name in STAGES:
        if name == "model_input":
            meta = dict(dtype="<f4", layout="NCHW", channels="RGB")
        else:
            meta = dict(dtype="|u1", layout="HWC", channels="BGR") if name in stages else None
        declared[name] = [meta, meta]
    require(preview["context"] == {key: dict(wh=wh, declared=declared)})
    # The no-preview CI mode only uses aggregate spatial statistics.
    for item in preview["items"].values():
        keys(item, "first spatial")
        if different:
            check_first(item["first"], stages["model_input"], wh)
        else:
            require(item["first"] is None)
        spatial = item["spatial"]
        keys(spatial, "p999_abs row column region_count regions")
        for field in ("p999_abs", "region_count", "regions"):
            require(identical(spatial[field], stages["model_input"][field]))
        for name in ("row", "column"):
            check_axis(spatial[name], stages["model_input"][name + "_mae"])
    if "raw" in view:
        embedded = view["raw"].encode()
    else:
        decoder = zlib.decompressobj()
        embedded = decoder.decompress(base64.b64decode(view["raw_zlib"], validate=True), LIMIT + 1)
        require(decoder.eof and not decoder.unused_data)
    require(embedded == raw)
    change_digest = digest(files[folder + "/changes.json"]) if changes else None
    check_handoff(view, report, analysis, changes, change_digest)
    return checked_template(prefix, report), suffix


def validate(files, root, *, diff=False, control=False, revision=None, run_id=None):
    require(not root.is_symlink() and not os.path.lexists(root / "baseline/changes.json"))
    suite = member(root / "spec/suite.json")
    reference = member(root / "reference/run.json")
    ref = decode(reference)
    (sample,) = decode(suite)["cases"]
    (source,) = ref["cases"]
    require(
        ref["suite_sha256"] == digest(suite)
        and source["id"] == sample["id"]
        and HASH.fullmatch(sample["source_sha256"])
        and source["source_sha256"] == sample["source_sha256"]
    )
    for name, stage in source["stages"].items():
        require(name in STAGES and stage["file"] == f"data/0000-{name}.npy")
        require(fingerprint(root / "reference" / stage["file"]) == stage["sha256"])
    if revision:
        require(fingerprint(root / "images/chart.png") == sample["source_sha256"])
    previous = None
    template = None
    for folder, program, verdict in [
        ("baseline", "before", "DIFF"),
        ("verified", "current", "DIFF" if diff else "PASS"),
    ]:
        raw = files[folder + "/report.json"]
        report = decode(raw)
        build = decode(files[folder + "/build.json"])
        require(report["mode"] in ("input", "full"))
        policy = member(root / "spec" / (report["mode"] + ".json"))
        check_report(report, verdict, sample, ref, decode(policy))
        keys(
            build,
            "format report_sha256 ref_sha256 policy_sha256 previous_build_sha256 changes_sha256 capture",
        )
        cap = build["capture"]
        keys(cap, "identity run_sha256")
        identity = cap["identity"]
        keys(identity, "suite_sha256 program_sha256 job cases")
        job = identity["job"]
        keys(job, "revision job_id")
        (case,) = identity["cases"]
        keys(case, "id source_sha256 model_input_sha256 challenge")
        encoded = (json.dumps(identity, ensure_ascii=False, indent=2) + "\n").encode()
        require(
            build["format"] == "pixelaudit.build/1"
            and build["report_sha256"] == digest(raw)
            and cap["run_sha256"] == report["cand_sha256"]
            and identity["program_sha256"] == fingerprint(root / program)
            and identity["suite_sha256"] == report["suite_sha256"] == digest(suite)
            and "ci-live-" + digest(encoded)[:56] == report["cand_id"]
            and build["policy_sha256"] == report["policy_sha256"] == digest(policy)
            and build["ref_sha256"] == report["ref_sha256"] == digest(reference)
            and re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", job["revision"])
            and int(job["revision"], 16)
            and TOKEN.fullmatch(job["job_id"])
            and case["id"] == sample["id"]
            and case["source_sha256"] == sample["source_sha256"]
            and HASH.fullmatch(case["model_input_sha256"])
            and HASH.fullmatch(case["challenge"])
        )
        if revision:
            require(job == dict(revision=revision, job_id=f"{run_id}.{program}"))
            require(member(root / (folder + ".stdout.json")) == raw)
            for side, filename in [("ref", "reference"), ("cand", "candidate")]:
                require(
                    report[side + "_producer"]
                    == decode(member(Path(__file__).with_name(filename + ".json")))
                )
        if previous is None:
            require(build["previous_build_sha256"] is None and build["changes_sha256"] is None)
            template = check_view(files, folder, report, job, None)
            previous = build
            if control:
                return
            continue
        old = previous["capture"]["identity"]
        changes = decode(files["verified/changes.json"])
        require(
            changes
            == dict(
                schema=1,
                previous_sha256=previous["report_sha256"],
                current_sha256=build["report_sha256"],
                environment_changes=[],
                cases=[dict(id=sample["id"], change="persistent" if diff else "resolved")],
            )
            and build["previous_build_sha256"] == digest(files["baseline/build.json"])
            and build["changes_sha256"] == digest(files["verified/changes.json"])
            and build["policy_sha256"] == previous["policy_sha256"]
            and job["revision"] == old["job"]["revision"]
            and job["job_id"] != old["job"]["job_id"]
            and case["challenge"] != old["cases"][0]["challenge"]
        )
        require(template == check_view(files, folder, report, job, changes))


def main(root, *, control=False, diff=False, retain=False, revision=None, run_id=None, anchor=None):
    files = {}
    for folder in ("baseline", "verified"):
        for name in ["report.json", "build.json", "analysis.json", "index.html"] + (
            ["changes.json"] if folder == "verified" else []
        ):
            files[f"{folder}/{name}"] = member(root / folder / name)
        if folder == "baseline":
            observed = digest("".join(map(digest, files.values())).encode())
            if control:
                break
            if revision:
                require(anchor == observed)
    validate(files, root, diff=diff, control=control, revision=revision, run_id=run_id)
    if control:
        return observed
    if diff:
        if not retain:
            return
        # A failed job may retain only the five JSON bindings, never a view or analysis.
        files = {
            name: data
            for name, data in files.items()
            if name.split("/")[-1] in {"report.json", "build.json", "changes.json"}
        }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    with zipfile.ZipFile(buffer) as z:
        require(set(z.namelist()) == files.keys() and all(z.read(k) == v for k, v in files.items()))
    with (root / "reports.zip").open("xb") as out:
        out.write(buffer.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    for flag in ("control", "diff", "retain"):
        parser.add_argument("--" + flag, action="store_true")
    for flag in ("revision", "run-id", "anchor"):
        parser.add_argument("--" + flag)
    args = parser.parse_args()
    try:
        require(bool(args.revision) == bool(args.run_id))
        require(not args.diff or (args.revision and args.anchor and not args.control))
        result = main(**vars(args))
        if args.control:
            print(result)
    except (
        OSError,
        TypeError,
        ValueError,
        KeyError,
        IndexError,
        OverflowError,
        RecursionError,
        zlib.error,
        zipfile.BadZipFile,
    ):
        print("Unverified or incomplete CI evidence.", file=sys.stderr)
        sys.exit(2)
