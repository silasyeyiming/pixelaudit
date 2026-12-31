"""Synchronous transport for opt-in deterministic, trusted live/2 producers."""

import hashlib
import os
import re
import sys
from pathlib import Path

_KEYS = (
    "PIXELAUDIT_CASE",
    "PIXELAUDIT_CHALLENGE",
    "PIXELAUDIT_INPUT",
    "PIXELAUDIT_OUTPUT",
    "PIXELAUDIT_CAPTURE_SCOPE",
)


def serve(produce):
    """Call produce() once by default. A resident callback must make a fresh Live."""
    if os.environ.get("PIXELAUDIT_RESIDENT") != "1":
        return produce()
    print("READY\tpixelaudit.resident/1", flush=True)
    count = 0
    while True:
        raw = sys.stdin.buffer.readline(4097)
        if not raw:
            return
        if len(raw) > 4096 or not raw.endswith(b"\n"):
            raise ValueError("invalid capture frame")
        op, seq, case, nonce, digest, scope, path, directory = raw[:-1].decode("utf-8").split("\t")
        count += 1
        if (
            op != "RUN"
            or seq != str(count)
            or scope not in ("default", "input")
            or not re.fullmatch(r"[0-9a-f]{64}", nonce)
            or hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest
            or any(Path(directory).iterdir())
        ):
            raise ValueError("invalid resident request")
        try:
            os.environ.update(zip(_KEYS, (case, nonce, path, directory), strict=False))
            if scope == "input":
                os.environ[_KEYS[-1]] = "input"
            else:
                os.environ.pop(_KEYS[-1], None)
            produce()
        finally:
            for k in _KEYS:
                os.environ.pop(k, None)
        print("\t".join(["DONE", seq, case, nonce, digest]), flush=True)
