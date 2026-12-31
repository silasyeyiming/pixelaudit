"""Check a compare/recheck handoff against trusted, local report files.

This checks identities and agreement, not the origin of the reports. It does
not execute HTML, run producers, read captures, or perform a fresh comparison.
"""

import argparse
import base64
import hashlib
import json
import math
import os
import re
import stat
import sys
import zlib
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

LIMIT = 8 << 20
STAGES = ("decoded", "resized", "letterbox", "model_input")
DIFFERENCES = {"VALUE", "ABI", "SHAPE", "GEOMETRY", "NONFINITE", "RANGE"}
CHANGES = {
    ("DIFF", "PASS"): "resolved",
    ("PASS", "PASS"): "unchanged",
    ("DIFF", "DIFF"): "persistent",
    ("PASS", "DIFF"): "new",
}


def check(ok):
    if not ok:
        raise ValueError("inconsistent handoff")


def same(a, b):
    # Browsers serialize e.g. 0.0 as 0. Permit that exact, lossless
    # representation for a reference float only. Never equate true with 1,
    # or a submitted float with a required integer count.
    if type(b) is Decimal and type(a) is int and abs(a) <= 2**53 - 1:
        check(a == b)
        return
    check(type(a) is type(b))
    if isinstance(b, dict):
        check(a.keys() == b.keys())
        for key, value in b.items():
            same(a[key], value)
    elif isinstance(b, list):
        for left, right in zip(a, b, strict=True):
            same(left, right)
    else:
        check(a == b)


def unique(pairs):
    d = dict(pairs)
    check(len(d) == len(pairs))
    return d


def finite(raw):
    # Parse the received token before any binary rounding. 0.0, 0e-8 and
    # browser-rendered 0 are equal; 1e-400 and 0 are not.
    check(len(raw) <= 128)
    try:
        n = Decimal(raw)
    except InvalidOperation as err:
        raise ValueError("invalid number") from err
    check(n.is_finite() and -324 <= n.adjusted() <= 308)
    return n


def read(path, limit=LIMIT):
    check(not path.parent.is_symlink() and not path.is_symlink() and path.is_file())
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_size <= limit)
        data = f.read(limit + 1)
        check(len(data) == info.st_size)
        return data


def parse(data):
    return json.loads(data, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)


def load(path, digest=None):
    data = read(path)
    sha = hashlib.sha256(data).hexdigest()
    if digest is not None:
        same(digest, sha)
    return parse(data), sha


def check_quantization(obj):
    check(type(obj) is dict and set(obj) == {"scale", "zero_point"})
    scale, zero = obj["scale"], obj["zero_point"]
    check(type(scale) in (int, Decimal) and 0 < float(scale) <= sys.float_info.max)
    check(type(zero) is int and -128 <= zero <= 127)


def check_jpeg(obj):
    check(type(obj) is dict and set(obj) == {"coding", "encoded_wh", "exif_orientation"})
    check(obj["coding"] in ("baseline", "progressive"))
    wh, orientation = obj["encoded_wh"], obj["exif_orientation"]
    check(type(wh) is list and len(wh) == 2 and all(type(n) is int and 1 <= n <= 8192 for n in wh))
    check(orientation is None or (type(orientation) is int and 1 <= orientation <= 8))


def input_contract(policy):
    check(type(policy["schema"]) is int)
    if policy["schema"] == 1:
        check("model_input" not in policy)
        return "NCHW", (0.0, 1.0)
    check(policy["schema"] == 2)
    rule = policy["model_input"]
    check(set(rule) - {"quantization"} == {"layout", "channels", "dtype", "value_range"})
    check(rule["layout"] in ("NCHW", "NHWC"))
    check(rule["dtype"] in ("<f4", "<f2", "|i1") and rule["channels"] == "RGB")
    values = rule["value_range"]
    check(type(values) is list and len(values) == 2)
    check(all(type(x) in (int, Decimal) and math.isfinite(float(x)) for x in values))
    lo, hi = map(float, values)
    check(lo < hi)
    if rule["dtype"] == "|i1":
        check(-128 <= lo < hi <= 127 and lo.is_integer() and hi.is_integer())
        for k in ("atol", "rtol"):
            check(type(policy[k]) in (int, Decimal) and policy[k] == 0)
        if "quantization" in rule:
            check_quantization(rule["quantization"])
    else:
        check("quantization" not in rule)
    return rule["layout"], (lo, hi)


def check_metric_extent(name, d, pinned, layout):
    m = d["metrics"]
    shape = d["ref_shape"]
    check(len(shape) in (3, 4) and all(type(x) is int and 1 <= x <= 8192 for x in shape))
    # Protocol 1 omits layout. If both endpoints violate ABI, [1,3,h,3]
    # can have two physical interpretations. Keep every admissible extent.
    extents = []
    if (not pinned or name != "model_input") and len(shape) == 3 and shape[2] == 3:
        extents.append((shape[1], shape[0]))
    expected = layout if name == "model_input" else "HWC"
    if (not pinned or expected == "NCHW") and shape[:2] == [1, 3] and len(shape) == 4:
        extents.append((shape[3], shape[2]))
    if (not pinned or expected == "NHWC") and len(shape) == 4 and shape[0] == 1 and shape[3] == 3:
        extents.append((shape[2], shape[1]))
    check(extents)
    pixels, k = m["different_pixels"], m["different_elements"]
    check(type(pixels) is int and type(k) is int)
    check(0 <= pixels <= math.prod(shape) // 3 and pixels <= k <= 3 * pixels)
    peak, at = m["max_abs"], m["max_at_xyc"]
    check(type(peak) in (int, Decimal) and 0 <= peak <= 2 * (2**128 - 2**104))
    check((peak == 0) == (at is None))
    if at is not None:
        check(float(peak) >= 2.0**-149)
        check(type(at) is list and len(at) == 3 and all(type(v) is int and v >= 0 for v in at))
        x, y, c = at
        check(c < 3 and any(x < w and y < h for w, h in extents))


def typed_stage(name, d, policy):
    requested = policy.get("model_input", {}) if name == "model_input" else {}
    dtype = requested.get("dtype", "<f4" if name == "model_input" else "|u1")
    types = d.get("observed_dtypes")
    special = ("<f2", "|i1")
    if types is None:
        check("observed_dtypes" not in d and dtype not in special)
    else:
        check(type(types) is list and len(types) == 2)
        check(dtype in special or any(t in special for t in types))
        for side, t in zip(("ref", "cand"), types, strict=True):
            check((t is None) == (d[side + "_shape"] is None))
            codes = d[side + "_codes"]
            check(t in (None, "|u1", "|i1", "<f2", "<f4"))
            if "NONFINITE" in codes:
                check(t in ("<f2", "<f4"))
            if d["metrics"] is not None or d["status"] in ("PASS", "DIFF"):
                check(t == dtype or "ABI" in codes)
        if d["metrics"] is not None:
            check(types[0] is not None and types[0] == types[1])
    contract = requested.get("quantization")
    if "quantization" not in d:
        check(contract is None)
        return
    q = d["quantization"]
    check(name == "model_input" and types is not None)
    check(
        set(q)
        == {
            "expected",
            "ref",
            "cand",
            "ref_status",
            "cand_status",
            "diagnostic_only",
            "dequantized_max_abs",
        }
    )
    same(q["expected"], contract)
    same(q["diagnostic_only"], True)
    check(any(q[k] is not None for k in ("expected", "ref", "cand")))
    for side, t in zip(("ref", "cand"), types, strict=True):
        value = q[side]
        if value is not None:
            check(t == "|i1")
            check_quantization(value)
        if contract is None:
            status = "NOT_REQUESTED" if value is None else "UNEXPECTED"
        elif value is None:
            status = "MISSING"
        else:
            status = "MATCH" if value == contract else "MISMATCH"
        same(q[side + "_status"], status)
        if d["metrics"] is not None or d["status"] in ("PASS", "DIFF"):
            codes = d[side + "_codes"]
            check(("MISSING" in codes) == (status == "MISSING"))
            check(status not in ("MISMATCH", "UNEXPECTED") or "ABI" in codes)
    actual = q["dequantized_max_abs"]
    if contract is not None and q["ref"] == q["cand"] == contract and d["metrics"] is not None:
        trial = float(contract["scale"]) * float(d["metrics"]["max_abs"])
        if math.isfinite(trial):
            check(type(actual) in (int, Decimal) and float(actual) == trial)
            return
    check(actual is None)


def check_input_error(d, policy, pinned, limits):
    m = d["metrics"]
    n, k = math.prod(d["ref_shape"]), m["different_elements"]
    # Keep the original decimal tokens for identity checks. Reproduce the
    # producer's binary64 arithmetic only for the physical error bounds.
    values = (m["max_abs"], m["mean_abs"], policy["atol"], policy["rtol"])
    check(all(type(x) in (int, Decimal) and x >= 0 for x in values))
    peak, mean, atol, rtol = map(float, values)
    check(atol <= 1 and rtol <= 1)
    # New input types retain the actual shared physical dtype even when
    # both sides violated the declared ABI.
    dtype = d.get("observed_dtypes", [None])[0]
    if dtype in ("|i1", "|u1"):
        check(peak.is_integer() and 0 <= peak <= 255 and (k == 0) == (peak == 0))
        total = round(mean * n)
        check(total / n == mean and peak + max(k - 1, 0) <= total <= k * peak)
        return
    if pinned or dtype is not None:
        check(k == 0 or peak > atol)
    eps = sys.float_info.epsilon
    maximum = 2**128 - 2**104
    if dtype == "<f2":
        maximum = 65504
        check(peak <= 2 * maximum and (peak * 2**24).is_integer())
    ref_bound = min(max(map(abs, limits)), maximum)
    if "RANGE" in d["ref_codes"]:
        ref_bound = (
            maximum
            if "RANGE" in d["cand_codes"]
            else min(maximum, (ref_bound + peak) * (1 + 4 * eps))
        )
    limit = atol + rtol * ref_bound
    check(k > 0 or peak <= limit)
    # k differences, n-k within tolerance, and at least one peak.
    upper = k * peak + (n - k) * min(peak, limit)
    lower = peak + max(k - 1, 0) * atol
    slack = (n + 8) * eps
    check(lower * (1 - slack) <= n * mean <= upper * (1 + slack))


def check_shared_facts(case, policy):
    layout, limits = input_contract(policy)
    if "jpeg" in case:
        check_jpeg(case["jpeg"])
    for side in ("ref", "cand"):
        for code in ("SOURCE_MISMATCH", "CASE_SET"):
            found = [code in case["stages"][k][side + "_codes"] for k in STAGES]
            if any(found):
                check(all(found) and case[side + "_geometry"] is None)
    for name in STAGES:
        d = case["stages"][name]
        left, right = set(d["ref_codes"]), set(d["cand_codes"])
        metrics = d["metrics"]
        typed_stage(name, d, policy)
        if d["status"] == "SKIP" or (d["status"] == "INCOMPLETE" and metrics is None):
            continue
        if name == "resized":
            check("SHAPE" not in left | right)
        elif metrics is not None or ("ABI" not in d["codes"] and d["ref_shape"] == d["cand_shape"]):
            check(("SHAPE" in left) == ("SHAPE" in right))
        elif name == "decoded" and "ABI" not in d["codes"]:
            check("SHAPE" in left | right)
        if metrics is not None:
            same(d["ref_shape"], d["cand_shape"])
            pinned = "ABI" not in left or "ABI" not in right
            check_metric_extent(name, d, pinned, layout)
            peak = metrics["max_abs"]
            if pinned:
                if name != "model_input":
                    check(peak <= 255 and int(peak) == peak)
                elif "RANGE" not in left | right:
                    check(float(peak) <= limits[1] - limits[0])
            if name == "model_input":
                check_input_error(d, policy, pinned, limits)
            if metrics["max_abs"] == 0:
                check(("RANGE" in left) == ("RANGE" in right))
                check(metrics["different_elements"] == metrics["different_pixels"] == 0)
                check(metrics["mean_abs"] == 0 and metrics["max_at_xyc"] is None)
        check(("RANGE" in d["codes"]) == ("RANGE" in left | right))
        check(name == "model_input" or "RANGE" not in d["codes"])
        check(
            ("SHAPE" in d["codes"])
            == (d["ref_shape"] != d["cand_shape"] or "SHAPE" in left | right)
        )


def check_reference(before, current, policy):
    # Re-linking changed documents can preserve every outer digest. An
    # unchanged reference still has to give the same independent facts.
    def covered(stage):
        return stage["ref_shape"] is not None and stage["cand_shape"] is not None

    facts = {"SHAPE", "ABI", "RANGE", "NONFINITE"}
    check_shared_facts(before, policy)
    same(before["ref_geometry"], current["ref_geometry"])
    same(before.get("jpeg"), current.get("jpeg"))
    for name in STAGES:
        old = before["stages"][name]
        new = current["stages"][name]
        same(old["ref_shape"], new["ref_shape"])
        same(old.get("quantization", {}).get("ref"), new.get("quantization", {}).get("ref"))
        old_type, new_type = (r.get("observed_dtypes", [None])[0] for r in (old, new))
        if (old_type is not None and new_type is not None) or any(
            t in ("|i1", "<f2") for t in (old_type, new_type)
        ):
            same(old_type, new_type)
        if policy["mode"] == "full" and name == "resized":
            same(covered(old), covered(new))
        check(set(old["ref_codes"]) <= facts)
        if set(new["ref_codes"]) <= facts:
            same(old["ref_codes"], new["ref_codes"])
        else:
            # A missing or unreadable reference no longer establishes these
            # facts. It can support only an unverified transition.
            check(current["status"] == new["status"] == "INCOMPLETE")


def originals(report, brief=None):
    """Bind physical-check coverage. Never infer image access from matching claims."""
    cases = report["cases"]
    check(type(report["schema"]) is int)
    if report["schema"] == 1:
        check("originals" not in report and (brief is None or "originals" not in brief))
        check(all("ORIGINAL_INVALID" not in c["errors"] for c in cases))
        return {}
    same(report["schema"], 2)
    audit = report["originals"]
    same(audit["format"], "pixelaudit.originals/1")
    extra = audit["extra"]
    check(type(extra) is int and extra >= 0)
    if extra:
        check("CASE_SET" in report["errors"] and report["status"] == "INCOMPLETE")
    items = by_sample(audit["cases"], len(cases))
    projections = {}
    for i, case in enumerate(cases, 1):
        row = items[i]
        if "jpeg" in row:
            check_jpeg(row["jpeg"])
            check("jpeg" in case and row["decoded"] is True)
            same(row["jpeg"]["encoded_wh"], row["wh"])
            same(row["jpeg_match"], row["jpeg"] == case["jpeg"])
        else:
            check("jpeg_match" not in row and ("jpeg" not in case or row["decoded"] is not True))
        if row["reason"] in ("INVALID_JPEG", "INVALID_PNG"):
            check((row["reason"] == "INVALID_JPEG") == ("jpeg" in case))
        file_ok = (
            row["suite_match"] is True
            and row["size_match"] is True
            and row.get("jpeg_match", True) is True
        )
        if file_ok:
            check(row["decoded"] is True and len(row["wh"]) == 2)
            digest = row["sha256"]
            check(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
        verified = file_ok and row["ref_match"] == row["cand_match"] == "MATCH"
        check((row["reason"] is None) == verified)
        check(("ORIGINAL_INVALID" in case["errors"]) != file_ok)
        if not verified:
            check(case["status"] == "INCOMPLETE")
            check(all(d["metrics"] is None for d in case["stages"].values()))
        projections[i] = {
            "verified": verified,
            **{k: v for k, v in row.items() if k not in {"sample", "sha256"}},
        }
    count = sum(row["verified"] for row in projections.values())
    if brief is not None:
        same(
            brief["originals"],
            dict(requested=True, verified=count, failed=len(cases) - count, extra=extra),
        )
        for item in brief["cases"]:
            same(item["original"], projections[item["sample"]])
    else:
        check(extra == 0 and count == len(cases))
    return items


def verify_history(root, previous, brief, report, digest):
    if previous is None:
        check(brief["command"] == "compare" and not os.path.lexists(root / "changes.json"))
        check(
            not set(brief).intersection(
                {
                    "previous_sha256",
                    "current_sha256",
                    "changes_sha256",
                    "changes",
                    "environment_change_count",
                }
            )
        )
        return None
    check(brief["command"] == "recheck")
    old, prev = load(previous)
    # As in inspect, detached baselines are valid. An adjacent review
    # index for a named report must agree before it can support a change.
    index = previous.with_name("review.json")
    if previous.name.lower() == "report.json" and os.path.lexists(index):
        review, _ = load(index)
        same(review["format"], "pixelaudit.review/1")
        same(review["report_sha256"], prev)
    changes, change_digest = load(root / "changes.json")
    same(brief["changes_sha256"], change_digest)
    same(brief["current_sha256"], digest)
    same(brief["previous_sha256"], prev)
    same(changes["current_sha256"], digest)
    same(changes["previous_sha256"], prev)
    for key in (
        "schema",
        "scope",
        "mode",
        "policy",
        "engine_version",
        "ref_sha256",
        "ref_id",
        "ref_producer",
        "suite_sha256",
        "policy_sha256",
    ):
        same(old[key], report[key])
    for key in ("name", "entry"):
        same(old["cand_producer"][key], report["cand_producer"][key])
    check(old["status"] in {"PASS", "DIFF"} and not old["errors"])
    same(old["exit_code"], {"PASS": 0, "DIFF": 1}[old["status"]])
    baseline = originals(old)
    if baseline:
        current_originals = by_sample(report["originals"]["cases"], len(report["cases"]))
        for n, item in current_originals.items():
            if (
                item["suite_match"] is True
                and item["size_match"] is True
                and item.get("jpeg_match", True) is True
            ):
                for field in ("sha256", "wh"):
                    same(item[field], baseline[n][field])
    check(old["cand_id"] != report["cand_id"] and old["cand_sha256"] != report["cand_sha256"])
    counts = dict.fromkeys([*CHANGES.values(), "unverified"], 0)
    for before, current, delta in zip(old["cases"], report["cases"], changes["cases"], strict=True):
        check(before["id"] == current["id"] == delta["id"])
        check(before["status"] in {"PASS", "DIFF"})
        check_reference(before, current, report["policy"])
        expected = CHANGES.get((before["status"], current["status"]), "unverified")
        same(delta["change"], expected)
        counts[expected] += 1
    same(brief["changes"], counts)
    same(brief["environment_change_count"], len(changes["environment_changes"]))
    return changes


def inflate(data, limit):
    stream = zlib.decompressobj()
    raw = stream.decompress(base64.b64decode(data, validate=True), limit + 1)
    check(
        len(raw) <= limit and stream.eof and not stream.unused_data and not stream.unconsumed_tail
    )
    return raw


def projection(root, report):
    html = root / "index.html"
    if os.path.lexists(html):
        return html, False
    # Only the shipped demo uses a multi-scene page. Bind its parent
    # directory to this suite before reading any other scene.
    if (
        report["scope"] == "synthetic"
        and root.name in {"A-B-full", "A-D-input", "A-C-full", "A-E-full", "A-D-full"}
        and not root.is_symlink()
        and not root.parent.is_symlink()
        and (root.parent / "index.html").is_file()
    ):
        suite = root.parent / "evidence/suite.json"
        check(hashlib.sha256(read(suite)).hexdigest() == report["suite_sha256"])
        return root.parent / "index.html", True
    return html, False


def page(path, scene_digest=None):
    raw = read(path, 192 << 20)
    _, body = raw.split(b'<script id="payload" type="application/json">')
    payload, _ = body.split(b"</script>", 1)
    views = parse(payload)
    if scene_digest is None:
        (view,) = views
    else:
        check(len(views) == 5)
        (view,) = [v for v in views if v["agent"]["report_sha256"] == scene_digest]
    check(("raw" in view) != ("raw_zlib" in view))
    if "raw" in view:
        document = view["raw"].encode()
    else:
        document = inflate(view["raw_zlib"], LIMIT)
    for field, limit in (("handoffs", 4 * LIMIT), ("explain", LIMIT)):
        packed = field + "_zlib"
        if packed in view:
            check(field not in view)
            view[field] = parse(inflate(view[packed], limit))
    check(len(document) <= LIMIT)
    return view, document


def verify_arrays(brief, path):
    view, raw = page(path)
    report = parse(raw)
    same(report["format"], "pixelaudit.diff/1")
    same(brief["scope"], "arrays")
    digest = hashlib.sha256(raw).hexdigest()
    same(brief["report_sha256"], digest)
    detail = view["explain_raw"].encode()
    same(brief["explain_sha256"], hashlib.sha256(detail).hexdigest())
    doc = parse(detail)
    same(doc, view["explain"])
    same(doc["format"], "pixelaudit.explain/1")
    same(doc["scope"], "arrays")
    same(doc["report_sha256"], digest)
    for field in ("ref_sha256", "cand_sha256"):
        same(doc[field], report[field])
    byte = all(report[k] in ("|u1", "|i1") for k in ("ref_dtype", "cand_dtype"))
    for field in ("atol", "rtol"):
        effective = Decimal(0) if byte else report[field]
        same(doc[field], effective)
        same(brief[field], effective)
    for field in (
        "status",
        "exit_code",
        "ref_layout",
        "cand_layout",
        "ref_dtype",
        "cand_dtype",
        "first_at_xyc",
    ):
        same(brief[field], report[field])
    for field in ("ref_shape", "cand_shape", "ref_codes", "cand_codes", "codes", "metrics"):
        same(brief[field], report["result"][field])
    same(brief["explain"], {"fp16": doc["fp16"]})
    same(brief["explain_note"], doc["note"])
    expected = view["agent"]
    if "explain_sha256" not in expected:
        (patch,) = view["handoffs"]
        expected = expected | patch
    same(brief, expected)
    return dict(
        binding="MATCH",
        source_status=report["status"],
        source_exit_code=report["exit_code"],
        report_sha256=digest,
        history=False,
        html=True,
        explanation_bound=True,
        captures_rechecked=False,
    )


def verify_trial(root, brief, report, digest):
    path = root / "explain.json"
    if "explain_sha256" not in brief:
        check("explain_note" not in brief and all("explain" not in x for x in brief["cases"]))
        # A guided batch copy intentionally leaves optional trial data out.
        # A missing sidecar must not be silently accepted for an expanded copy.
        if os.path.lexists(path):
            check(projection(root, report)[0].is_file() and "selected_sample" not in brief)
        return None
    doc, sha = load(path)
    same(brief["explain_sha256"], sha)
    same(doc["format"], "pixelaudit.explain/1")
    same(doc["report_sha256"], digest)
    same(doc["scope"], report["scope"])
    same(brief["explain_note"], doc["note"])
    for field in ("atol", "rtol"):
        same(doc[field], report["policy"][field])
    trials = by_sample(doc["cases"], len(report["cases"]))
    for item in brief["cases"]:
        n = item["sample"]
        check(type(n) is int and 1 <= n <= len(doc["cases"]))
        expected = trials[n]
        same(item["explain"], {key: expected[key] for key in ("fp16", "padding")})
    return doc


def by_sample(items, count, *, patches=False):
    check(len(items) == count)
    index = {}
    for row in items:
        n = row["selected_sample" if patches else "sample"]
        check(type(n) is int and 1 <= n <= count and n not in index)
        if patches:
            same([item["sample"] for item in row["cases"]], [n])
        index[n] = row
    return index


def check_stage(checks, d, audit):
    m = d["metrics"]
    if m is None:
        numeric = "SKIP" if d["status"] == "SKIP" else "UNAVAILABLE"
    elif m["different_elements"]:
        numeric = "DIFF"
    else:
        numeric = "EQUAL" if m["max_abs"] == 0 else "WITHIN_TOLERANCE"
    same(checks["numeric"], numeric)
    for side in ("ref", "cand", "pair"):
        if side == "pair":
            codes = [c for c in d["codes"] if c not in d["ref_codes"] and c not in d["cand_codes"]]
        else:
            same(checks[side], audit[side])
            codes = d[side + "_codes"]
        errors = [c for c in codes if c not in DIFFERENCES]
        if side != "pair" and audit[side]["state"] == "FAILED":
            reason = audit[side]["reason"]
            if reason not in errors:
                errors.append(reason)
        same(checks["evidence"][side], errors)
        same(checks["contract"][side], [c for c in codes if c in DIFFERENCES and c != "VALUE"])


def check_input_documents(report, evidence):
    """Bind original spellings and compare the actual suite rows before sorting."""
    docs = evidence["input_documents"]
    check(type(docs) is dict and set(docs) == {"suite_base64", "policy_base64"})

    def original(name):
        text = docs[name + "_base64"]
        check(type(text) is str and 0 < len(text) <= LIMIT)
        data = base64.b64decode(text, validate=True)
        check(base64.b64encode(data).decode("ascii") == text)
        same(hashlib.sha256(data).hexdigest(), report[name + "_sha256"])
        return parse(data)

    policy = original("policy")
    # The hashed original can spell a binary64 endpoint as a large
    # integer (e.g. 10000000000000000). Compare its exact decimal
    # value to the writer's 1e16, without relaxing browser-copy checks.
    check(type(policy) is dict)
    model = policy.get("model_input")
    if model is not None:
        check(type(model) is dict)
        values = model["value_range"]
        check(type(values) is list)
        model["value_range"] = [Decimal(x) if type(x) is int else x for x in values]
        if "quantization" in model:
            q = model["quantization"]
            check_quantization(q)
            if type(q["scale"]) is int:
                q["scale"] = Decimal(q["scale"])
    same(policy, report["policy"])
    suite = original("suite")
    check(type(suite) is dict and set(suite) == {"schema", "kind", "suite_id", "cases"})
    check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", suite["suite_id"]))
    same(suite["kind"], report["scope"])
    same(suite["schema"], 2 if any("jpeg" in c for c in report["cases"]) else 1)
    check(type(suite["cases"]) is list and 1 <= len(suite["cases"]) == len(report["cases"]) <= 1000)
    seen = set()
    for i, (row, case) in enumerate(zip(evidence["cases"], report["cases"], strict=True)):
        pos = row["suite"]
        check(type(pos) is int and 0 <= pos < len(suite["cases"]) and pos not in seen)
        seen.add(pos)
        sample = suite["cases"][pos]
        fields = {"id", "source_sha256", "wh"}
        if "jpeg" in case:
            fields.add("jpeg")
            same(sample["jpeg"], case["jpeg"])
        check(type(sample) is dict and set(sample) == fields)
        check(re.fullmatch(r"[0-9a-f]{64}", sample["source_sha256"]))
        same(sample["id"], case["id"])
        same(sample["wh"], row["source_wh"])
        if "originals" in report:
            observed = report["originals"]["cases"][i]
            digest = observed["sha256"]
            same(
                observed["suite_match"],
                None if digest is None else digest == sample["source_sha256"],
            )
        if evidence["current"]["mode"] == "LIVE_PAIR":
            for side in ("ref", "cand"):
                capture = evidence["current"]["sources"][side]["identity"]["cases"][i]
                same(capture["source_sha256"], sample["source_sha256"])


def check_evidence_binding(root, report, digest, attachment_digest):
    """Check the supplemental identities. Use inspect --json=2 to verify all stage facts."""
    review, _ = load(root / "review.json")
    same(review["format"], "pixelaudit.review/1")
    evidence, packet = load(root / "evidence.json")
    same(review["evidence_sha256"], packet)
    same(evidence["format"], "pixelaudit.evidence/2")
    same(evidence["engine_version"], report["engine_version"])
    check_input_documents(report, evidence)
    current = evidence["current"]
    for obj in (review, current):
        same(obj["report_sha256"], digest)
        same(obj["attachments_sha256"], attachment_digest)
    for obj, field, name in (
        (current, "explain_sha256", "explain.json"),
        (evidence, "changes_sha256", "changes.json"),
    ):
        path = root / name
        pin = hashlib.sha256(read(path)).hexdigest() if os.path.lexists(path) else None
        same(obj[field], pin)
        same(review.get(field), pin)
    sources = current["sources"]
    for field in ("suite_sha256", "policy_sha256"):
        same(sources[field], report[field])
    for key in ("ref", "cand"):
        same(sources[key]["run_sha256"], report[key + "_sha256"])
        same(sources[key]["run_id"], report[key + "_id"])
    for i, (row, case) in enumerate(zip(evidence["cases"], report["cases"], strict=True), 1):
        same(row["id"], case["id"])
        same(row["sample"], i)
        if "jpeg" in case:
            same(row["source_wh"], case["jpeg"]["encoded_wh"])
        for stage in STAGES:
            result = case["stages"][stage]
            declarations = row["current"][stage]
            observed = result.get("observed_dtypes")
            for j, side in enumerate(("ref", "cand")):
                item = declarations[side]
                if item is None:
                    check(result[side + "_shape"] is None)
                    continue
                same(item["shape"], result[side + "_shape"])
                if observed is not None:
                    same(item["dtype"], observed[j])
                else:
                    check(item["dtype"] in ("<f4", "|u1"))
                if "quantization" in item:
                    check_quantization(item["quantization"])
                same(item.get("quantization"), result.get("quantization", {}).get(side))


def verify(brief_path, root, previous=None):
    brief, _ = load(brief_path)
    same(brief["format"], "pixelaudit.agent/1")
    same(brief["redacted"], True)
    if brief["command"] == "diff":
        check(previous is None)
        return verify_arrays(brief, root)
    # This example is for offline snapshot handoffs. Bound builds have their
    # own build manifest and require a verification of the actual CI job.
    same(brief["build_bound"], False)
    check(not os.path.lexists(root / "build.json"))
    report, digest = load(root / "report.json")
    same(brief["report_sha256"], digest)
    for field in ("scope", "mode", "status", "exit_code", "errors"):
        same(brief[field], report[field])
    same(brief["exit_code"], {"PASS": 0, "DIFF": 1, "INCOMPLETE": 2}[report["status"]])
    for field in ("target_wh", "atol", "rtol"):
        same(brief[field], report["policy"][field])
    if report["policy"]["schema"] == 2:
        same(brief["model_input"], report["policy"]["model_input"])
    else:
        check("model_input" not in brief)
    audit, sha = load(root / "attachments.json")
    same(brief["attachments_sha256"], sha)
    same(audit["format"], "pixelaudit.attachments/1")
    same(audit["report_sha256"], digest)
    same(brief["attachments"], audit["summary"])
    if report["policy"]["schema"] == 2 or any(
        "jpeg" in c or any("observed_dtypes" in d for d in c["stages"].values())
        for c in report["cases"]
    ):
        check_evidence_binding(root, report, digest, sha)
    analysis, _ = load(root / "analysis.json")
    same(analysis["report_sha256"], digest)
    same(analysis["summary"], brief["summary"])
    originals(report, brief)
    changes = verify_history(root, previous, brief, report, digest)
    trial = verify_trial(root, brief, report, digest)
    cases = report["cases"]
    missing = [c["status"] == "INCOMPLETE" for c in cases]
    diffs = [c["first_diff"] is not None for c in cases]
    failed = [i for i, c in enumerate(cases, 1) if c["status"] != "PASS"]
    same(
        brief["summary"],
        dict(
            total=len(cases),
            passed=len(cases) - len(failed),
            incomplete=sum(missing),
            confirmed_diff=sum(diffs),
            input_diff=sum(
                bool(DIFFERENCES.intersection(c["stages"]["model_input"]["codes"])) for c in cases
            ),
            incomplete_with_diff=sum(m and d for m, d in zip(missing, diffs, strict=True)),
        ),
    )
    same(
        brief["skipped"],
        {s: sum(c["stages"][s]["status"] == "SKIP" for c in cases) for s in STAGES},
    )
    errors = Counter()
    by_ordinal = by_sample(audit["cases"], len(cases))
    for i, case in enumerate(cases, 1):
        row = by_ordinal[i]
        check_shared_facts(case, report["policy"])
        found = {code for s in STAGES for code in case["stages"][s]["codes"]}
        for s in STAGES:
            found.update(v["reason"] for v in row["stages"][s].values() if v["state"] == "FAILED")
        errors.update(found)
    same(brief["error_counts"], dict(errors))
    if "selected_sample" in brief:
        n = brief["selected_sample"]
        check(type(n) is int and 1 <= n <= len(cases))
        expected = [n]
    else:
        # Same public sampling contract as the CLI, checked from the full report.
        chosen = []
        for kind in ((True, True), (True, False), (False, True)):
            index = next((i for i in failed if (missing[i - 1], diffs[i - 1]) == kind), None)
            if index is not None:
                chosen.append(index)
        expected = sorted((chosen + [i for i in failed if i not in chosen])[:3])
    same([c["sample"] for c in brief["cases"]], expected)
    same(brief["omitted_cases"], len(set(failed) - set(expected)))
    for item in brief["cases"]:
        i = item["sample"] - 1
        check("id" not in item and ("original" in item) == ("originals" in report))
        for key, value in cases[i].items():
            if key != "id":
                same(item[key], value)
        for stage in STAGES:
            check_stage(
                item["checks"][stage], cases[i]["stages"][stage], by_ordinal[i + 1]["stages"][stage]
            )
        if changes is not None:
            same(item["change"], changes["cases"][i]["change"])
        else:
            check("change" not in item)
    html, multi = projection(root, report)
    complete = False
    if os.path.lexists(html):
        view, document = page(html, digest if multi else None)
        same(hashlib.sha256(document).hexdigest(), digest)
        same(view["changes"], changes)
        if trial is not None:
            same(view["explain"], trial)
        expected_brief = view["agent"]
        patches = by_sample(view["handoffs"], len(cases), patches=True)
        if "selected_sample" in brief:
            expected_brief = expected_brief | patches[brief["selected_sample"]]
        same(brief, expected_brief)
        complete = True
    elif os.path.lexists(root / "handoff.json"):
        independent = root / "handoff.json"
        check(not os.path.samefile(independent, brief_path))
        expected_brief, _ = load(independent)
        same(brief, expected_brief)
        complete = True
    return {
        "binding": "MATCH" if complete else "PARTIAL",
        "source_status": report["status"],
        "source_exit_code": report["exit_code"],
        "report_sha256": digest,
        "history": changes is not None,
        "html": html.exists(),
        "explanation_bound": trial is not None,
        "captures_rechecked": False,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("brief", type=Path)
    p.add_argument("report_dir", type=Path)
    p.add_argument("--previous", type=Path)
    args = p.parse_args()
    try:
        result = verify(args.brief, args.report_dir, args.previous)
        print(json.dumps(result))
        if result["binding"] != "MATCH":
            print("缺少独立交接原文，只核对了部分字段，不能采信其余内容。", file=sys.stderr)
            sys.exit(2)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OverflowError,
        RecursionError,
        AttributeError,
        zlib.error,
    ):
        print("交接无法核对，请检查报告原文、附件审计、试算、复验历史和所选样本。", file=sys.stderr)
        sys.exit(2)
