"""Recompute the four synthetic band runs and verify three real PixelAudit archives.

Run from a source kit with the packages in tests/requirements.txt installed.
Only the bundled synthetic PNG is read as an image. No model is required.
"""

import argparse
import hashlib
import json
import struct
import subprocess
from pathlib import Path

import numpy as np
import PIL
from PIL import Image

SOURCE = Path(__file__).resolve().parents[1] / "tests/golden/bands-719.png"
SOURCE_SHA = "16b22b760c4ddaf303692d1b8cccf1b9d8cba1a6fe18f3c794ba93cc56aa77ca"
SIZE = 640
PAD = 114
STAGES = ("decoded", "resized", "letterbox", "model_input")
RUNS = ("fault", "fixed", "missing", "reference")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    with path.open("x", encoding="utf-8") as file:
        json.dump(obj, file, indent=2, ensure_ascii=False, allow_nan=False)
        file.write("\n")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reference(source):
    """Pillow nearest-neighbour resize with nearest-even height and RGB canvas."""
    with Image.open(source) as image:
        width, height = image.size
        h = round(height * SIZE / width)
        resized = image.resize((SIZE, h), Image.Resampling.NEAREST)
        canvas = Image.new("RGB", (SIZE, SIZE), (PAD,) * 3)
        canvas.paste(resized, (0, (SIZE - h) // 2))
        stages = [np.asarray(x)[:, :, ::-1].copy() for x in (image, resized, canvas)]
        tensor = np.asarray(canvas).transpose(2, 0, 1)[None].astype("<f4") / np.float32(255)
    return [*stages, tensor]


def candidate(source, *, truncate, omit_input=False):
    """Decode anew. Use integer arithmetic for height and pixel-centre lookup."""
    with Image.open(source) as image:
        bgr = np.asarray(image)[:, :, ::-1].copy()
    height, width, _ = bgr.shape
    h, remainder = divmod(height * SIZE, width)
    if not truncate and (2 * remainder > width or (2 * remainder == width and h % 2)):
        h += 1
    rows = (2 * np.arange(h) + 1) * height // (2 * h)
    cols = (2 * np.arange(SIZE) + 1) * width // (2 * SIZE)
    resized = bgr[rows[:, None], cols]
    top = (SIZE - h) // 2
    canvas = np.pad(resized, ((top, SIZE - h - top), (0, 0), (0, 0)), constant_values=PAD)
    if omit_input:
        return [bgr, resized, canvas, None]
    lookup = np.array([i / 255 for i in range(256)], dtype="<f4")
    tensor = lookup[canvas[:, :, ::-1].transpose(2, 0, 1)][None]
    return [bgr, resized, canvas, tensor]


def write_run(root, name, source):
    target = root / name
    (target / "data").mkdir(parents=True)
    truncate = name == "fault"
    if name == "reference":
        arrays = reference(source)
        method = "pillow-nearest"
    else:
        arrays = candidate(source, truncate=truncate, omit_input=name == "missing")
        method = "integer-centres"
    h = arrays[1].shape[0]
    top = (SIZE - h) // 2
    geometry = dict(
        resized_wh=[SIZE, h], pad_ltrb=[0, top, 0, SIZE - h - top], evidence="synthetic"
    )
    stages = {}
    for stage, array in zip(STAGES, arrays, strict=True):
        if array is None:
            continue
        path = target / "data" / (stage + ".npy")
        with path.open("xb") as file:
            np.save(file, np.ascontiguousarray(array), allow_pickle=False)
        tensor = stage == "model_input"
        stages[stage] = dict(
            file=path.relative_to(target).as_posix(),
            sha256=digest(path),
            shape=list(array.shape),
            dtype=array.dtype.str,
            layout="NCHW" if tensor else "HWC",
            channels="RGB" if tensor else "BGR",
        )
    rule = "truncate" if truncate else "nearest-even"
    run = dict(
        schema=1,
        run_id=name,
        suite_sha256=digest(root / "suite.json"),
        producer=dict(
            name=method,
            version="1",
            kind="synthetic",
            platform="offline",
            entry="four-bands",
            model_family="fixture-no-model",
            libraries=[f"numpy={np.__version__}", f"pillow={PIL.__version__}"],
            settings=["center=true", "pad=114", "auto=false", f"rounding={rule}"],
        ),
        cases=[
            dict(id="bands-719", source_sha256=digest(source), stages=stages, geometry=geometry)
        ],
    )
    write(target / "run.json", run)


def truth():
    """Independent of the generated arrays and the CLI. Numbers refer to the supplied image."""

    def fp(value):
        return struct.unpack("<f", struct.pack("<f", value / 255))[0]

    return dict(
        coordinates="zero-based [x,y,c], boxes [x0,y0,x1,y1) with exclusive right and bottom",
        ideal_height=359.5,
        heights=dict(reference=360, fault=359, fixed=360, missing=360),
        pads_ltrb=dict(
            reference=[0, 140, 0, 140],
            fault=[0, 140, 0, 141],
            fixed=[0, 140, 0, 140],
            missing=[0, 140, 0, 140],
        ),
        stages=list(STAGES),
        outcomes={
            "fault": [1, "DIFF", ["PASS", "DIFF", "DIFF", "DIFF"]],
            "fixed": [0, "PASS", ["PASS"] * 4],
            "missing": [2, "INCOMPLETE", ["PASS", "PASS", "PASS", "INCOMPLETE"]],
        },
        differing_row=499,
        pixels=640,
        elements=1920,
        peaks={
            "letterbox": dict(max_at_xyc=[320, 499, 2], max_abs=133),
            "model_input": dict(max_at_xyc=[320, 499, 0], max_abs=fp(247) - fp(114)),
        },
        object_xyxy=[640, 0, 960, 719],
    )


def measure_row(root):
    """Check each pixel, independently of CLI summaries and previews."""
    measured = {}
    for stage, peak in truth()["peaks"].items():
        a, b = [
            np.load(root / name / "data" / (stage + ".npy"), allow_pickle=False)
            for name in ("reference", "fault")
        ]
        if stage == "model_input":
            a, b = [t[0].transpose(1, 2, 0) for t in (a, b)]
        delta = np.abs(a.astype(float) - b.astype(float))
        mask = delta > (1e-6 if stage == "model_input" else 0)
        rows = np.flatnonzero(mask.any(axis=(1, 2))).tolist()
        require(rows == [499] and mask[499].all(), f"{stage} differs outside the expected band")
        y, x, c = np.unravel_index(delta.argmax(), delta.shape)
        where = [int(x), int(y), int(c)]
        require(where == peak["max_at_xyc"] and delta.max() == peak["max_abs"], stage + " peak")
        measured[stage] = dict(
            rows=rows,
            pixels=int(mask.any(axis=2).sum()),
            elements=int(mask.sum()),
            max_at_xyc=where,
            max_abs=float(delta.max()),
            ref_at_peak=a[y, x].tolist(),
            cand_at_peak=b[y, x].tolist(),
        )
    return measured


def downstream(root):
    """A deterministic colour threshold followed by two coordinate mappings."""
    boxes, hashes = {}, {}
    for name in ("reference", "fixed"):
        path = root / name / "data/model_input.npy"
        hashes[name] = digest(path)
        red, green, blue = np.load(path, allow_pickle=False)[0]
        y, x = np.nonzero((red > 0.95) & (green > 0.7) & (blue < 0.3))
        boxes[name] = [int(x.min()), int(y.min()), int(x.max()) + 1, int(y.max()) + 1]
    require(hashes["reference"] == hashes["fixed"], "Fixed input still differs")
    require(boxes["fixed"] == boxes["reference"] == [320, 140, 480, 500], "Colour mask changed")
    x0, y0, x1, y1 = boxes["fixed"]
    restored = [2 * x0, (y0 - 140) * 719 / 360, 2 * x1, (y1 - 140) * 719 / 360]
    # The defective mapping treats the entire padded canvas as real image content.
    wrong = [2 * x0, y0 * 719 / 640, 2 * x1, y1 * 719 / 640]
    require(restored == truth()["object_xyxy"] and wrong != restored, "Invalid negative control")
    return dict(
        synthetic=True,
        model_executed=False,
        input_sha256=hashes,
        detector="RGB threshold R>0.95 G>0.70 B<0.30",
        canvas_xyxy=boxes,
        source_xyxy=restored,
        wrong_source_xyxy=wrong,
        defect="Used full canvas height instead of removing padding and scaling content height.",
        next_checks=["raw outputs", "coordinate restoration", "postprocessing"],
    )


def generate(root):
    """Create all candidate evidence before a reference run exists."""
    require(digest(SOURCE) == SOURCE_SHA, "Bundled synthetic PNG changed")
    root.mkdir(mode=0o700)
    (root / "originals").mkdir()
    source = root / "originals" / SOURCE.name
    source.write_bytes(SOURCE.read_bytes())
    write(
        root / "suite.json",
        dict(
            schema=1,
            suite_id="geometry-01",
            kind="synthetic",
            cases=[dict(id="bands-719", source_sha256=digest(source), wh=[1280, 719])],
        ),
    )
    write(
        root / "policy.json",
        dict(
            schema=1,
            policy_id="strict-full",
            mode="full",
            target_wh=[SIZE, SIZE],
            atol=1e-6,
            rtol=0,
        ),
    )
    write(root / "expected.json", truth())
    for name in RUNS:
        write_run(root, name, source)
    write(root / "row-check.json", measure_row(root))
    write(root / "downstream.json", downstream(root))


def replay(root, binary, version):
    commands = []
    binary_sha256 = digest(binary)
    logs = root / "commands"
    logs.mkdir()

    def run(label, code, args):
        result = subprocess.run(
            [binary, *args], cwd=root, capture_output=True, stdin=subprocess.DEVNULL, timeout=90
        )
        for stream in ("stdout", "stderr"):
            (logs / (label + "." + stream)).write_bytes(getattr(result, stream))
        commands.append(dict(label=label, args=args, exit_code=result.returncode))
        write(logs / (label + ".json"), commands[-1])
        require(result.returncode == code, f"{label} returned {result.returncode}, see commands/")
        return result.stdout

    for name, (code, status, expected_stages) in truth()["outcomes"].items():
        directory = "report-" + name
        folder = root / directory
        action = ["recheck", "--previous-run", "fault"] if name == "fixed" else ["compare"]
        run(
            name,
            code,
            [
                *action,
                "--suite",
                "suite.json",
                "--policy",
                "policy.json",
                "--originals",
                "originals",
                "--ref",
                "reference",
                "--cand",
                name,
                "--explain",
                "--preview",
                "local",
                "-o",
                directory,
            ],
        )
        report = json.loads((folder / "report.json").read_bytes())
        (case,) = report["cases"]
        require(report["status"] == status and report["exit_code"] == code, f"{name} status")
        require(
            report["ref_sha256"] == digest(root / "reference/run.json")
            and report["cand_sha256"] == digest(root / name / "run.json")
            and report["policy_sha256"] == digest(root / "policy.json")
            and report["suite_sha256"] == digest(root / "suite.json"),
            f"{name} source",
        )
        stages = case["stages"]
        require([stages[s]["status"] for s in STAGES] == expected_stages, f"{name} stages")
        if name == "fault":
            require(stages["resized"]["metrics"] is None, "Different shapes were compared")
            for stage, peak in truth()["peaks"].items():
                measured = stages[stage]["metrics"]
                require(
                    peak.items() <= measured.items()
                    and measured["different_pixels"] == 640
                    and measured["different_elements"] == 1920,
                    stage + " metrics",
                )
        if name == "fixed":
            require(
                digest(folder / "previous.json") == digest(root / "report-fault/report.json"),
                "Recomputed history differs from the first report",
            )
            require(all(s["metrics"]["max_abs"] == 0 for s in stages.values()), "Fixed run differs")
        pin = digest(folder / "review.json")
        prior = ["--previous", directory + "/previous.json"] if name == "fixed" else []
        output = run(
            name + "-read",
            code,
            ["inspect", directory, "--all", "--expect", pin, "--answer=" + version, *prior],
        )
        answer = json.loads(output)
        require(
            answer["format"] == "pixelaudit.answer/" + version
            and answer["status"] == status
            and answer["read_status"] == "OK"
            and answer["expectation"] == "MATCH"
            and answer["report_sha256"] == digest(folder / "report.json")
            and answer["review_sha256"] == pin
            and answer["checks"]["history"] == ("RECOMPUTED" if prior else "NONE")
            and answer["originals"]["verified"] == 1
            and answer["captures_rechecked"] is False,
            f"{name} archive",
        )
        write(root / (name + ".json"), answer)
        print(f"{name}  {status} ({code})  {directory}/index.html", flush=True)

    require(digest(binary) == binary_sha256, "Executable changed during comparison")
    files = {
        p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob("*")) if p.is_file()
    }
    write(
        root / "manifest.json",
        dict(
            synthetic=True,
            generator_sha256=digest(Path(__file__)),
            binary_sha256=binary_sha256,
            generation_order=list(RUNS),
            answer_version=version,
            commands=commands,
            sha256=files,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary", type=Path, required=True, help="Trusted local PixelAudit executable"
    )
    parser.add_argument("--out", type=Path, required=True, help="A new directory")
    parser.add_argument("--answer-version", choices=("2", "3"), default="3")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    root = args.out.absolute()
    if root.exists() or root.is_symlink():
        parser.error("Output already exists. Choose a fresh directory.")
    generate(root)
    replay(root, binary, args.answer_version)


if __name__ == "__main__":
    main()
