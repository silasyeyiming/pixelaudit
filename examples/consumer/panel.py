#!/usr/bin/env python3
"""Read an indicator panel, ignoring the two side rails."""

import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image


def classify(path):
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"))
    region = rgb[:, 1:-1, :]
    tensor = np.ascontiguousarray(region.transpose(2, 0, 1)[None], dtype=np.float32)
    tensor /= np.float32(255)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(
        str(Path(__file__).with_name("panel.onnx")), options, providers=["CPUExecutionProvider"]
    )
    scores = session.run(["means"], {"panel": tensor})[0]
    print(("stop", "ready", "waiting")[int(scores.argmax())])


if __name__ == "__main__":
    classify(sys.argv[1])
