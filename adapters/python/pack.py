"""Wrap a complete local C++ snapshot set without invoking either model."""

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
from pixelaudit_capture import MAX_ARRAY, MAX_JSON, Capture, _object, _require, load_suite


def regular(path, limit):
    _require(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= limit,
        f"unsafe or oversized {path.name}",
    )
    return path


def read(path):
    return json.loads(
        regular(path, MAX_JSON).read_text(encoding="utf-8"), object_pairs_hook=_object
    )


def snapshot(path):
    with regular(path, MAX_ARRAY).open("rb") as f:
        _require(np.lib.format.read_magic(f) == (1, 0), "expected NPY v1.0")
        shape, fortran, dt = np.lib.format.read_array_header_1_0(f)
        _require(
            len(shape) in (3, 4) and all(type(x) is int and 1 <= x <= 8192 for x in shape),
            "unsupported shape",
        )
        _require(
            not fortran and dt.str in ("|u1", "<f4", "<f2", "|i1"),
            "expected C-order uint8, int8, little-endian float16 or float32",
        )
        _require(
            f.tell() + math.prod(shape) * dt.itemsize == os.fstat(f.fileno()).st_size,
            "payload length mismatch",
        )
        array = np.fromfile(f, dtype=dt, count=math.prod(shape))
        return array.reshape(shape)


def pack(suite, root, producer, run_id, out, layout, channels, image_channels):
    cases, _ = load_suite(suite)
    _require(root.is_dir() and not root.is_symlink(), "invalid snapshots root")
    _require(
        not out.resolve().is_relative_to(root.resolve()), "keep capture separate from snapshots"
    )
    dirs = {p.name for p in root.iterdir() if p.name != ".DS_Store"}
    _require(dirs == set(cases), "snapshot IDs do not match suite")
    images = ("decoded", "resized", "letterbox")
    allowed = {
        "geometry.json",
        "quantization.json",
        "model_input.npy",
        *(s + ".npy" for s in images),
        ".DS_Store",
    }
    with Capture(out, suite, run_id, read(producer)) as writer:
        for key in sorted(cases):
            folder = root / key
            _require(
                folder.is_dir() and not folder.is_symlink(), "expected a regular sample directory"
            )
            files = {p.name for p in folder.iterdir()}
            original = "source.jpg" if "jpeg" in cases[key] else "source.png"
            _require(
                files <= allowed | {original} and original in files,
                "unexpected snapshot name or missing original",
            )
            blob = regular(folder / original, MAX_ARRAY).read_bytes()
            with writer.case(key, blob):
                for stage in images:
                    if stage + ".npy" in files:
                        writer.image(stage, snapshot(folder / (stage + ".npy")), image_channels)
                if "geometry.json" in files:
                    geo = read(folder / "geometry.json")
                    _require(
                        set(geo) == {"resized_wh", "pad_ltrb", "evidence"}
                        and geo["evidence"] == "observed",
                        "only measured geometry is accepted",
                    )
                    writer.geometry(geo["resized_wh"], geo["pad_ltrb"])
                q = None
                if "quantization.json" in files:
                    _require("model_input.npy" in files, "quantization without a tensor")
                    q = read(regular(folder / "quantization.json", 1024))
                    _require(type(q) is dict, "expected a quantization object")
                if "model_input.npy" in files:
                    writer.tensor(
                        snapshot(folder / "model_input.npy"), layout, channels, quantization=q
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("suite", "root", "producer", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--layout", choices=["NCHW", "NHWC", "HWC"], required=True)
    parser.add_argument("--channels", choices=["RGB", "BGR"], required=True)
    parser.add_argument("--image-channels", choices=["RGB", "BGR"], required=True)
    try:
        pack(**vars(parser.parse_args()))
    except (ValueError, IndexError, KeyError, TypeError, OSError, EOFError) as error:
        parser.error(str(error))
