"""Rebuild the offline illustration from three verified synthetic CLI archives.

The checked-in HTML provides bilingual copy, layout and controls. All pixel
strips, both canvases, all six evidence digests and the version are rebuilt.
Requires the source kit and the dependencies listed in tests/requirements.txt.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STATES = ("fault", "fixed", "missing")


def encode(data):
    buffer = io.BytesIO()
    Image.fromarray(data).save(buffer, format="PNG", compress_level=9)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def source_pixels(run):
    """Use the actual model input and verify its correspondence to letterbox."""
    tensor = np.load(run / "model_input.npy", allow_pickle=False)
    pixels = np.load(run / "letterbox.npy", allow_pickle=False)[:, :, ::-1]
    expected = pixels.transpose(2, 0, 1)[None].astype("<f4") / np.float32(255)
    if not np.array_equal(tensor, expected):
        raise ValueError("Cannot render the model input as exact byte RGB")
    return pixels


def illustration(root):
    ref, fault, fixed = (
        source_pixels(root / name / "data") for name in ("reference", "fault", "fixed")
    )
    delta = np.abs(ref.astype(int) - fault.astype(int)).max(axis=-1).astype(np.uint8)
    if (
        not np.array_equal(ref, fixed)
        or np.any(delta[:499])
        or np.any(delta[500:])
        or np.count_nonzero(delta[499]) != 640
        or ref[499, 320].tolist() != [247, 185, 63]
        or fault[499, 320].tolist() != [114, 114, 114]
        or delta[499, 320] != 133
    ):
        raise ValueError("The measured row has changed. Review all captions before rebuilding.")
    images = {
        "full-ref": (ref,),
        "full-cand": (fault, fixed),
        "zoom-ref": (ref[499:500],),
        "zoom-cand": (fault[499:500], fixed[499:500]),
        "zoom-abs": (delta[499:500], np.zeros_like(delta[499:500])),
    }
    for y in (498, 499, 500):
        images[f"row-{y}-ref"] = (ref[y : y + 1],)
        images[f"row-{y}-cand"] = (fault[y : y + 1], fixed[y : y + 1])
    return images


def render(root):
    text = (HERE / "index.html").read_text(encoding="utf-8")
    images = illustration(root)

    def image_tag(match):
        name = match[1]
        original, *rerun = images.pop(name)
        attr = f' data-fixed="{encode(rerun[0])}"' if rerun else ""
        return f'<img id="{name}" alt="" src="{encode(original)}"{attr}>'

    text = re.sub(r'<img id="([^"]+)"[^>]*>', image_tag, text)
    if images:
        raise ValueError("Missing image slots")
    reports = [root / f"report-{state}" for state in STATES]
    versions = {
        json.loads((path / "report.json").read_bytes())["engine_version"] for path in reports
    }
    if len(versions) != 1:
        raise ValueError("Cannot mix output from multiple CLI versions")
    version = versions.pop()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.-]+)?", version):
        raise ValueError("Unexpected engine version")
    text, count = re.subn(
        r"PixelAudit · [0-9][^<]*</strong>", f"PixelAudit · {version}</strong>", text
    )
    if count != 1:
        raise ValueError("Unexpected version field")
    for state, report in zip(STATES, reports, strict=True):
        pins = [
            hashlib.sha256((report / name).read_bytes()).hexdigest()
            for name in ("report.json", "review.json")
        ]
        pin = iter(pins)
        marker = f'<span class="only-{state}">'
        text, count = re.subn(
            marker + r"[a-f0-9]{64}</span>",
            lambda _, marker=marker, pin=pin: marker + next(pin) + "</span>",
            text,
        )
        if count != 2:
            raise ValueError(f"Missing report or review digest for {state}")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="Trusted local CLI")
    parser.add_argument("--out", type=Path, required=True, help="New .html file")
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("Use a new output file")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "cases"
        subprocess.run(
            [
                sys.executable,
                "-IB",
                str(ROOT / "examples/y499.py"),
                "--binary",
                str(args.binary.resolve(strict=True)),
                "--out",
                str(root),
            ],
            check=True,
        )
        html = render(root).encode("utf-8")
    with args.out.open("xb") as file:
        file.write(html)
    print(f"{hashlib.sha256(html).hexdigest()}  {args.out.name}")


if __name__ == "__main__":
    main()
