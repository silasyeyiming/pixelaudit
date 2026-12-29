"""Create two small, synthetic NPY 1.0 inputs with Python's standard library."""

import argparse
import struct
from pathlib import Path


def fixture(candidate):
    # One image, channel-first planes, row-major. No model or user input.
    header = b"{'descr': '<f4', 'fortran_order': False, 'shape': (1, 3, 4, 6), }"
    header += b" " * (-(10 + len(header) + 1) % 64) + b"\n"
    values = [0.125] * 24 + [0.25] * 24 + [0.5] * 24
    if candidate:
        for c, value in enumerate((0.625, 0.5, 0.375)):
            values[c * 24 + 1 * 6 + 2] = value
    return (
        b"\x93NUMPY\x01\x00"
        + struct.pack("<H", len(header))
        + header
        + struct.pack("<72f", *values)
    )


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    outputs = [(folder / name, fixture(i)) for i, name in enumerate(("ref.npy", "cand.npy"))]
    if any(p.exists() or p.is_symlink() for p, _ in outputs):
        raise FileExistsError("Pick a directory without ref.npy or cand.npy.")
    for path, data in outputs:
        with path.open("xb") as stream:
            stream.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output directory for the examples")
    generate(parser.parse_args().out)
