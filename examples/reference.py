#!/usr/bin/env python3
"""Small RGB PNG reference pipeline for the live-capture example."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters/python"))
from pixelaudit_capture import Live


def main():
    job = Live()
    with Image.open(job.input) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32) / np.float32(255)
    job.tensor(tensor)


if __name__ == "__main__":
    from pixelaudit_resident import serve

    serve(main)
