#!/usr/bin/env python3
"""Reference producer for the synthetic no-resize CPU example."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "adapters/python"))
from pixelaudit_capture import Live


def main():
    job = Live()
    with Image.open(job.input) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    h, w = rgb.shape[:2]
    if not job.input_only:
        # The adapter packs even a negative-stride NumPy view correctly.
        bgr = rgb[:, :, ::-1]
        for stage in ("decoded", "resized", "letterbox"):
            job.image(stage, bgr)
        job.geometry((w, h), (0, 0, 0, 0))
    nchw = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype="<f4")
    job.tensor(nchw / np.float32(255))


if __name__ == "__main__":
    main()
