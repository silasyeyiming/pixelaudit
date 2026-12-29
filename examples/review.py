"""Build a fully synthetic, local handoff exercise. Requires NumPy, no models.

Generate fresh reference, before, mixed, regression and corrected snapshots.
Independently check the expected statuses and compare every exported report
with the non-diagnostic command. Never use this as a real deployment baseline.
"""

import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
W, H, TOP, BOTTOM = 160, 128, 11, 21
CONTROL = "pair-01"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    raw = (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()
    with path.open("xb") as f:
        f.write(raw)
    return sha(raw)


def pattern(seed):
    # This is the original BGR chart, with an identity resize.
    y, x = np.indices((H - TOP - BOTTOM, W))
    return np.stack(
        ((x + seed * y) % 256, (5 * x + 3 * y + seed) % 256, (y * 7 + seed * 13) % 256), axis=-1
    ).astype("u1")


def original(chart):
    """Encode the synthetic BGR chart as exact, lossless RGB8 PNG bytes."""

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    h, w, _ = chart.shape
    rows = b"".join(b"\0" + row[:, ::-1].tobytes() for row in chart)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def save_array(folder, name, stage, tensor):
    rel = f"data/{name}-{stage}.npy"
    p = folder / rel
    with p.open("xb") as f:
        np.save(f, np.ascontiguousarray(tensor), allow_pickle=False)
    model = stage == "model_input"
    return dict(
        file=rel,
        sha256=sha(p.read_bytes()),
        shape=list(tensor.shape),
        dtype=tensor.dtype.str,
        layout="NCHW" if model else "HWC",
        channels="RGB" if model else "BGR",
    )


def capture(root, name, suite, suite_sha):
    folder = root / name
    (folder / "data").mkdir(parents=True)
    run = dict(
        schema=1,
        run_id="run-" + name,
        suite_sha256=suite_sha,
        producer=dict(
            kind="synthetic",
            name="chart-ref" if name == "ref" else "chart-candidate",
            version="1",
            platform="offline",
            entry="chart",
            model_family="fixture-no-model",
            libraries=["numpy=" + np.__version__],
            settings=["layout=NCHW", "channels=RGB"],
        ),
        cases=[],
    )
    for i, sample in enumerate(suite["cases"], 1):
        chart = pattern(i + 10 if i == 4 and name == "mixed" else i)
        fill_change = name in {"before", "mixed"} and i == 2
        half_change = name in {"before", "mixed", "regression"} and i == 3
        interior_change = name in {"mixed", "regression"} and i == 5
        canvas = np.empty((H, W, 3), "u1")
        canvas[:] = [125, 118, 103] if fill_change else [91, 103, 126]
        canvas[TOP : H - BOTTOM] = chart
        if interior_change:
            canvas[65, 46, 1] ^= 1
        data = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype("<f4") / np.float32(255)
        if half_change:
            data = data.astype("<f2").astype("<f4")
        arrays = dict(decoded=chart, resized=chart, letterbox=canvas, model_input=data)
        if name == "mixed" and i == 3:
            del arrays["decoded"]
        run["cases"].append(
            dict(
                id=sample["id"],
                source_sha256=sha(original(chart)),
                geometry=dict(
                    resized_wh=[W, H - TOP - BOTTOM],
                    pad_ltrb=[0, TOP, 0, BOTTOM],
                    evidence="synthetic",
                ),
                stages={s: save_array(folder, sample["id"], s, v) for s, v in arrays.items()},
            )
        )
    write(folder / "run.json", run)


def exercise(cli, out):
    out.mkdir()
    records = out / "records"
    records.mkdir()
    suite = dict(
        schema=1,
        suite_id="training-charts",
        kind="synthetic",
        cases=[
            dict(
                id=f"pair-{i:02d}",
                source_sha256=sha(original(pattern(i))),
                wh=[W, H - TOP - BOTTOM],
            )
            for i in range(1, 6)
        ],
    )
    (records / "originals").mkdir()
    for i, item in enumerate(suite["cases"], 1):
        (records / "originals" / (item["id"] + ".png")).write_bytes(original(pattern(i)))
    digest = write(records / "suite.json", suite)
    write(
        records / "policy.json",
        dict(schema=1, policy_id="training-fp32", mode="full", target_wh=[W, H], atol=1e-5, rtol=0),
    )
    for name in ("ref", "before", "mixed", "regression", "corrected"):
        capture(records, name, suite, digest)
    # Independent copies so trying the standard entry never changes the
    # manual-flag fixtures. Keep the wrong source and missing stage intact.
    for candidate in ("before", "mixed", "corrected"):
        batch = out / "batches" / candidate
        batch.mkdir(parents=True)
        for member in ("suite.json", "policy.json"):
            shutil.copyfile(records / member, batch / member)
        for src, dst in (
            ("ref", "reference"),
            (candidate, "candidate"),
            ("originals", "originals"),
        ):
            shutil.copytree(records / src, batch / dst)
    events = []

    def run(cmd, code):
        proc = subprocess.run([cli, *cmd], cwd=out, capture_output=True, timeout=90)
        check(
            proc.returncode == code,
            (cmd, "unexpected exit", proc.returncode, proc.stderr.decode()[:180]),
        )
        events.append(dict(argv=cmd, exit_code=proc.returncode, stdout_sha256=sha(proc.stdout)))
        return proc.stdout

    def verify(copy, path, old=None):
        args = [sys.executable, "-I", HERE / "verify_handoff.py", copy, path]
        if old:
            args.extend(["--previous", old])
        p = subprocess.run(args, cwd=out, capture_output=True, timeout=30)
        check(
            p.returncode == 0 and json.loads(p.stdout)["explanation_bound"],
            (path, "handoff mismatch"),
        )

    previous = "before/report.json"
    summaries = {}
    for name, code, old in (
        ("before", 1, False),
        ("mixed", 2, False),
        ("regression", 1, True),
        ("corrected", 0, True),
    ):
        args = (["recheck", "--previous", previous] if old else ["compare"]) + [
            "--suite",
            "records/suite.json",
            "--policy",
            "records/policy.json",
            "--ref",
            "records/ref",
            "--cand",
            "records/" + name,
        ]
        brief = run([*args, "-o", name, "--agent", "--explain"], code)
        copy = name + "-agent.json"
        (out / copy).write_bytes(brief)
        verify(copy, name, previous if old else None)
        doc = json.loads(brief)
        report = (out / name / "report.json").read_bytes()
        plain = run([*args, "-o", "plain-" + name, "--no-html", "--json"], code)
        check(plain == report and doc["report_sha256"] == sha(report), "verdict changed")
        for key in ["attachments.json", "analysis.json"] + (["changes.json"] if old else []):
            check(
                (out / name / key).read_bytes() == (out / ("plain-" + name) / key).read_bytes(), key
            )
        control = json.loads(report)["cases"][0]
        check(control["id"] == CONTROL and control["status"] == "PASS", "control failure")
        if old:
            changes = json.loads((out / name / "changes.json").read_bytes())
            expected = (
                ["unchanged", "resolved", "persistent", "unchanged", "new"]
                if code
                else ["unchanged", "resolved", "resolved", "unchanged", "unchanged"]
            )
            check([x["change"] for x in changes["cases"]] == expected, "unexpected history")
        if name == "mixed":
            check(
                doc["summary"]
                == dict(
                    total=5,
                    passed=1,
                    incomplete=2,
                    confirmed_diff=3,
                    input_diff=3,
                    incomplete_with_diff=1,
                ),
                "mixed coverage",
            )
            for sample in (2, 3, 4, 5):
                path = f"mixed-sample-{sample}"
                selected = run(
                    [
                        *args,
                        "--explain",
                        "--agent",
                        "--sample",
                        str(sample),
                        "--no-html",
                        "-o",
                        path,
                    ],
                    code,
                )
                file = path + ".json"
                (out / file).write_bytes(selected)
                verify(file, "mixed")
                item = json.loads(selected)["cases"][0]
                pad = item["explain"]["padding"]
                half = item["explain"]["fp16"]
                check(item["sample"] == sample, "wrong sample")
                if sample == 2:
                    check(
                        pad["status"] == "FILL_ONLY"
                        and pad["regions"]["content"]["different_pixels"] == 0,
                        "fill",
                    )
                elif sample == 3:
                    check(
                        half["status"] == "EXACT"
                        and half["informative"]
                        and item["status"] == "INCOMPLETE",
                        "half precision",
                    )
                elif sample == 4:
                    check(
                        pad["reason"] == half["reason"] == "SOURCE_MISMATCH"
                        and all(
                            item["checks"][stage][side]["state"] == "VERIFIED"
                            for stage in item["checks"]
                            for side in ("ref", "cand")
                        ),
                        "quarantine",
                    )
                else:
                    check(
                        pad["status"] == "CONTENT_DIFF"
                        and pad["regions"]["content"]["first_at_xyc"] == [46, 65, 1],
                        "one pixel",
                    )
        summaries[name] = dict(
            status=doc["status"],
            report_sha256=sha(report),
            summary=doc["summary"],
            changes=doc.get("changes"),
        )
    for name, code in [("before", 1), ("mixed", 2), ("corrected", 0)]:
        dest = "batch-" + name
        args = (
            ["recheck", "--previous", "batch-before/report.json"]
            if name == "corrected"
            else ["compare"]
        )
        copy = dest + "-agent.json"
        (out / copy).write_bytes(
            run([*args, "--batch", "batches/" + name, "--agent", "-o", dest], code)
        )
        verify(copy, dest, "batch-before/report.json" if name == "corrected" else None)
        raw = (out / dest / "review.json").read_bytes()
        doc = json.loads(raw)
        check(doc["originals"]["verified"] == 5 - (name == "mixed"), "actual PNG checks")
        audit = ["inspect", dest, "--expect", sha(raw), "--agent"]
        if name == "corrected":
            audit += ["--previous", "batch-before/report.json"]
        for sample in (1, 5):
            result = run([*audit, "--sample", str(sample)], code)
            answer = json.loads(result)
            expected_case = doc["cases"][sample - 1].copy()
            if name == "corrected" and "previous_status" in answer["cases"][0]:
                prior = json.loads((out / "batch-before/report.json").read_bytes())
                expected_case["previous_status"] = prior["cases"][sample - 1]["status"]
            check(
                answer["read_status"] == "OK"
                and answer["source_exit_code"] == code
                and answer["expectation"] == "MATCH"
                and answer["cases"] == [expected_case],
                "portable handover",
            )
            (out / (dest + f"-inspect-{sample}.json")).write_bytes(result)
    quick = run(
        [
            "diff",
            "records/ref/data/pair-03-model_input.npy",
            "records/before/data/pair-03-model_input.npy",
            "--atol",
            "0.00001",
            "--explain",
            "--agent",
            "-o",
            "arrays.html",
        ],
        1,
    )
    (out / "arrays-agent.json").write_bytes(quick)
    verify("arrays-agent.json", "arrays.html")
    write(
        out / "evidence.json",
        dict(
            kind="synthetic",
            version=subprocess.check_output([cli, "--version"], text=True).strip(),
            executable_sha256=sha(cli.read_bytes()),
            runs=events,
            results=summaries,
        ),
    )
    print("SYNTHETIC_REVIEW_VERIFIED", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cli", type=Path, default=HERE.parent / "pixelaudit")
    ns = parser.parse_args()
    exercise(ns.cli.resolve(strict=True), ns.out.absolute())
