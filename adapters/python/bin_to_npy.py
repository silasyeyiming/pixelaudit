"""Explicit BIN -> C-order NPY conversion. No implicit shape, offset or stride guesses."""

import argparse
import math
import os
import tempfile
from pathlib import Path

import numpy as np


def convert(src, dest, shape, layout, dtype, endian, strides, offset, trailing):
    def check(ok, message):
        if not ok:
            raise ValueError(message)

    check(src.is_file() and not src.is_symlink(), "regular BIN file required")
    check(
        len(shape) == len(strides) == len(layout) and all(0 < n <= 8192 for n in shape),
        "provide each dimension and byte stride",
    )
    dims = dict(zip(layout, shape, strict=True))
    check(dims.get("N", 1) == 1 and dims["C"] == 3, "single three-channel input required")
    formats = {
        ("u8", "none"): "|u1",
        ("i8", "none"): "|i1",
        ("f16", "little"): "<f2",
        ("f32", "little"): "<f4",
        ("f32", "big"): ">f4",
    }
    check(
        (dtype, endian) in formats,
        "specify little/big for f32, little for f16, or none for u8/i8",
    )
    dt = np.dtype(formats[dtype, endian])
    check(
        min(offset, trailing) >= 0 and all(v > 0 for v in strides),
        "only positive byte strides and nonnegative offsets supported",
    )
    span = dt.itemsize
    for count, step in reversed(list(zip(shape, strides, strict=True))):
        check(step >= span or count == 1, "overlapping or noncanonical array strides")
        span += (count - 1) * step
    size = src.stat().st_size
    check(
        offset + span + trailing == size,
        "file length mismatch, specify exact leading and trailing byte counts",
    )
    check(
        size <= 256 << 20
        and math.prod(shape) * dt.itemsize + 128 <= 256 << 20
        and max(strides) <= 256 << 20,
        "256 MiB budget exceeded",
    )
    raw = src.read_bytes()
    check(len(raw) == size, "source changed during read")
    view = np.ndarray(shape, dtype=dt, buffer=raw, offset=offset, strides=strides)
    result = np.ascontiguousarray(view, dtype=dt.newbyteorder("<"))
    with tempfile.NamedTemporaryFile(dir=dest.parent) as f:
        np.lib.format.write_array(f, result, version=(1, 0), allow_pickle=False)
        f.flush()
        os.link(f.name, dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--dtype", choices=["u8", "i8", "f16", "f32"], required=True)
    parser.add_argument("--endian", choices=["none", "little", "big"], required=True)
    parser.add_argument("--layout", choices=["HWC", "NCHW", "NHWC"], required=True)
    for flag in ("shape", "strides"):
        parser.add_argument("--" + flag, nargs="+", type=int, required=True)
    for flag in ("offset", "trailing"):
        parser.add_argument("--" + flag, type=int, default=0)
    try:
        convert(**vars(parser.parse_args()))
    except (OSError, ValueError, OverflowError) as error:
        parser.error(str(error))
