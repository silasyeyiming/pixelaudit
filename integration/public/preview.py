import zlib
from base64 import b64decode

import numpy as np


def unpack(pixels):
    data = zlib.decompress(b64decode(pixels["data"]))
    if "encoding" not in pixels:
        return data
    raw = np.frombuffer(data, dtype=np.uint8).reshape(2, -1)
    step = 1 if pixels["layout"] == "NCHW" else 3
    left = np.cumsum(raw[0].reshape(-1, step), dtype=np.uint8, axis=0).ravel()
    packed = np.stack([left, left + raw[1]])
    if pixels["encoding"] == "indexed32":
        return np.asarray(pixels["palette"], dtype="<u4")[packed].tobytes()
    assert pixels["encoding"] == "delta8"
    return packed.tobytes()
