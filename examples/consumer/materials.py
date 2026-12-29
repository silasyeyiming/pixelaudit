"""Build a local ONNX channel-mean classifier and synthetic panel inputs."""

import sys
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper
from PIL import Image


def prepare(dest):
    dest.mkdir()
    image = helper.make_tensor_value_info("panel", TensorProto.FLOAT, [1, 3, 9, 14])
    means = helper.make_tensor_value_info("means", TensorProto.FLOAT, [1, 3])
    op = helper.make_node("ReduceMean", ["panel"], ["means"], axes=[2, 3], keepdims=0)
    graph = helper.make_graph([op], "channel_means", [image], [means])
    model = helper.make_model(graph, ir_version=8, opset_imports=[helper.make_opsetid("", 13)])
    onnx.checker.check_model(model)
    onnx.save(model, dest / "panel.onnx")
    png = dest / "images"
    png.mkdir()
    for c, label in enumerate(("stop", "ready", "waiting")):
        frame = np.zeros((9, 16, 3), np.uint8)
        frame[:, (0, -1), :] = [251, 22, 44]
        frame[:, 1:-1, c] = np.arange(128, 128 + 126, dtype=np.uint8).reshape(9, 14)
        Image.fromarray(frame).save(png / (label + ".png"))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
