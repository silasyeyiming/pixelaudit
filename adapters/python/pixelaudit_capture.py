"""Synchronous PixelAudit protocol 1 writer. Only NumPy is needed."""

import ctypes
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import zlib
from contextlib import contextmanager
from pathlib import Path

import numpy as np

MAX_ARRAY = 256 << 20
MAX_JSON = 8 << 20
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SETTINGS = set(
    "auto backend batch center channels color decode device dtype fill imgsz interpolation layout mean normalize pad padding rect resize rounding scale scale_fill scale_up scaleup std stride swap_rb target target_wh value_range".split()
)


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _object(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result), "duplicate JSON key")
    return result


def _encode(value):
    data = (json.dumps(value, allow_nan=False, indent=2) + "\n").encode()
    _require(len(data) <= MAX_JSON, "JSON over 8 MiB")
    return data


def _publish(src, dest):
    # Exclusively rename a complete directory, including when another writer
    # creates an empty destination between our existence check and commit.
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rc = libc.renamex_np(os.fsencode(src), os.fsencode(dest), 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rc = libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dest), 1)
    else:
        raise OSError("Atomic capture requires macOS or Linux")
    if rc:
        errno = ctypes.get_errno()
        raise OSError(errno, os.strerror(errno), dest)


def _producer(value):
    public = ("name", "version", "entry", "platform", "model_family")
    _require(set(value) == {*public, "kind", "libraries", "settings"}, "producer fields")
    _require(value["kind"] == "captured", "only captured suites are accepted")
    for field in public:
        _require(TOKEN.fullmatch(value[field]), f"use a public alias for {field}")
    for key in ("libraries", "settings"):
        entries = value[key]
        _require(type(entries) is list and 1 <= len(entries) <= 64, key)
        prev = ""
        for item in entries:
            k, _, v = item.partition("=")
            _require(
                TOKEN.fullmatch(k) and prev < k and re.fullmatch(r"[A-Za-z0-9._,+-]{1,80}", v),
                f"invalid, duplicate or unsorted {key}",
            )
            if key == "settings":
                _require(k in SETTINGS, "unsupported public setting")
            prev = k
    return json.loads(_encode(value))


def _dims(items, count, lower=1):
    return len(items) == count and all(type(n) is int and lower <= n <= 8192 for n in items)


def _check_array(stage, x):
    types = ("|u1", "<f4", "<f2", "|i1") if stage == "model_input" else ("|u1", "<f4")
    _require(
        type(x) is np.ndarray and x.dtype.str in types and x.nbytes + 128 <= MAX_ARRAY,
        "expected CPU uint8 or little-endian float32 (also float16 or int8 for model_input) <= 256 MiB",
    )


def _quantization(q, x):
    _require(
        type(x) is np.ndarray
        and x.dtype.str == "|i1"
        and type(q) is dict
        and set(q) == {"scale", "zero_point"},
        "expected per-tensor signed INT8 quantization",
    )
    scale, zero = q["scale"], q["zero_point"]
    _require(
        type(scale) in (int, float)
        and 0 < scale <= sys.float_info.max
        and math.isfinite(scale)
        and type(zero) is int
        and -128 <= zero <= 127,
        "invalid INT8 scale or zero point",
    )
    return dict(scale=float(scale), zero_point=zero)


def load_suite(path):
    path = Path(path)
    _require(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_JSON,
        "invalid suite file",
    )
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    _require(
        set(data) == {"schema", "suite_id", "kind", "cases"}
        and type(data["schema"]) is int
        and data["schema"] in (1, 2)
        and data["kind"] == "captured"
        and TOKEN.fullmatch(data["suite_id"]),
        "expected captured suite v1 (PNG) or v2 (includes JPEG)",
    )
    cases = {}
    _require(type(data["cases"]) is list and 1 <= len(data["cases"]) <= 1000, "suite size")
    for sample in data["cases"]:
        _require(
            set(sample) in ({"id", "source_sha256", "wh"}, {"id", "source_sha256", "wh", "jpeg"})
            and TOKEN.fullmatch(sample["id"])
            and re.fullmatch("[0-9a-f]{64}", sample["source_sha256"])
            and _dims(sample["wh"], 2),
            "invalid suite case",
        )
        if "jpeg" in sample:
            jpeg = sample["jpeg"]
            _require(
                type(jpeg) is dict
                and set(jpeg) == {"coding", "encoded_wh", "exif_orientation"}
                and jpeg["coding"] in ("baseline", "progressive")
                and _dims(jpeg["encoded_wh"], 2)
                and jpeg["encoded_wh"] == sample["wh"]
                and (
                    jpeg["exif_orientation"] is None
                    or (
                        type(jpeg["exif_orientation"]) is int and 1 <= jpeg["exif_orientation"] <= 8
                    )
                ),
                "invalid JPEG declaration",
            )
        _require(sample["id"] not in cases, "duplicate ID")
        cases[sample["id"]] = sample
    _require(
        (data["schema"] == 2) == any("jpeg" in s for s in cases.values()),
        "JPEG suite version mismatch",
    )
    return cases, digest(raw)


class Capture:
    """Use as a context manager. Each case must consume the bytes actually decoded."""

    def __init__(self, destination, suite, run_id, producer):
        self.dest = Path(destination).absolute()
        _require(not os.path.lexists(self.dest), "choose a new capture directory")
        _require(TOKEN.fullmatch(run_id), "invalid run ID")
        self.samples, suite_hash = load_suite(suite)
        self.run = dict(
            schema=1,
            run_id=run_id,
            suite_sha256=suite_hash,
            producer=_producer(producer),
            cases=[],
        )
        self._tmp = None
        self._current = None
        self._seen = set()
        self._size = 0
        self._closed = False
        self._failed = False

    def __enter__(self):
        _require(self._tmp is None and not self._closed, "capture already opened")
        self._tmp = tempfile.TemporaryDirectory(prefix=".capture-", dir=self.dest.parent)
        self._dir = Path(self._tmp.name)
        (self._dir / "data").mkdir()
        return self

    def __exit__(self, kind, value, tb):
        try:
            if kind is None:
                _require(
                    not self._failed
                    and self._current is None
                    and self._seen == self.samples.keys(),
                    "incomplete or failed capture",
                )
                self.run["cases"].sort(key=lambda item: item["id"])
                (self._dir / "run.json").write_bytes(_encode(self.run))
                _publish(self._dir, self.dest)
        finally:
            self._closed = True
            self._tmp.cleanup()

    @contextmanager
    def _guard(self):
        try:
            _require(
                self._tmp is not None and not self._closed and not self._failed,
                "capture is not open",
            )
            yield
        except BaseException:
            self._failed = True
            raise

    @contextmanager
    def case(self, sample_id, source_bytes):
        with self._guard():
            _require(
                self._current is None and sample_id in self.samples and sample_id not in self._seen,
                "unknown, repeated or overlapping case",
            )
            sha = digest(source_bytes)
            _require(
                sha == self.samples[sample_id]["source_sha256"],
                f"SOURCE_MISMATCH {sample_id}",
            )
            item = dict(id=sample_id, source_sha256=sha, stages={})
            self._current = item
            try:
                yield self
                if "geometry" in item:
                    g = item["geometry"]
                    w, h = g["resized_wh"]
                    left, top, right, bottom = g["pad_ltrb"]
                    for stage, wh in [
                        ("resized", [w, h]),
                        ("letterbox", [w + left + right, h + top + bottom]),
                    ]:
                        if stage in item["stages"]:
                            _require(
                                item["stages"][stage]["shape"][1::-1] == wh,
                                "GEOMETRY_INVALID",
                            )
                self.run["cases"].append(item)
                self._seen.add(sample_id)
            finally:
                self._current = None

    def geometry(self, resized_wh, pad_ltrb):
        with self._guard():
            _require(
                self._current is not None and "geometry" not in self._current,
                "invalid geometry call",
            )
            _require(
                _dims(resized_wh, 2) and _dims(pad_ltrb, 4, 0),
                "invalid measured dimensions",
            )
            self._current["geometry"] = dict(
                resized_wh=list(resized_wh),
                pad_ltrb=list(pad_ltrb),
                evidence="observed",
            )

    def image(self, stage, array, channels="BGR"):
        with self._guard():
            _require(stage in ("decoded", "resized", "letterbox"), "invalid image stage")
            self._snapshot(stage, array, "HWC", channels)

    def tensor(self, array, layout="NCHW", channels="RGB", *, quantization=None):
        with self._guard():
            self._snapshot("model_input", array, layout, channels)
            if quantization is not None:
                self._current["stages"]["model_input"]["quantization"] = _quantization(
                    quantization, array
                )

    def _snapshot(self, stage, x, layout, channels):
        _require(
            self._current is not None and stage not in self._current["stages"],
            "stage absent or duplicated",
        )
        _check_array(stage, x)
        shape = x.shape
        allowed = {
            "HWC": len(shape) == 3 and shape[2] == 3,
            "NCHW": len(shape) == 4 and shape[:2] == (1, 3),
            "NHWC": len(shape) == 4 and shape[0] == 1 and shape[-1] == 3,
        }
        _require(
            allowed.get(layout) and channels in ("RGB", "BGR") and _dims(shape, len(shape)),
            "unsupported shape, channels or layout",
        )
        if stage == "decoded":
            _require(
                list(shape[1::-1]) == self.samples[self._current["id"]]["wh"],
                "decoded shape mismatch",
            )
        # Numeric index avoids filename collisions on case-insensitive volumes.
        relative = f"data/{len(self._seen):04d}-{stage}.npy"
        path = self._dir / relative
        with path.open("xb") as file:
            np.lib.format.write_array(
                file, np.ascontiguousarray(x), version=(1, 0), allow_pickle=False
            )
        self._size += path.stat().st_size
        _require(
            self._size <= 16 << 30 and path.stat().st_size <= MAX_ARRAY,
            "array budget exceeded",
        )
        with path.open("rb") as file:
            sha = hashlib.file_digest(file, "sha256").hexdigest()
        self._current["stages"][stage] = dict(
            file=relative,
            sha256=sha,
            shape=list(shape),
            dtype=x.dtype.str,
            layout=layout,
            channels=channels,
        )


class Live:
    """One live case. input_only limits exports, never business preprocessing."""

    def __init__(self):
        self.input = Path(os.environ["PIXELAUDIT_INPUT"])
        self.case_id = os.environ["PIXELAUDIT_CASE"]
        self._out = Path(os.environ["PIXELAUDIT_OUTPUT"])
        self._nonce = os.environ["PIXELAUDIT_CHALLENGE"]
        scope = os.environ.get("PIXELAUDIT_CAPTURE_SCOPE")
        _require(scope in (None, "input"), "unsupported capture scope")
        self.input_only = scope == "input"
        self._started = False
        _require(
            re.fullmatch("[0-9a-f]{64}", self._nonce) and TOKEN.fullmatch(self.case_id),
            "invalid live capture",
        )
        _require(
            self.input.is_file()
            and not self.input.is_symlink()
            and self._out.is_dir()
            and not self._out.is_symlink(),
            "expected a private live workspace",
        )

    def _path(self, member):
        return self._out / (self._nonce + "." + member)

    def _write(self, member, *parts):
        # Every live/2 record covers the complete file, including NPY shape.
        # Keep the large contiguous array in place and only buffer its header.
        prefix = f"pixelaudit.live/2 {self._nonce} {self.case_id} {member} ".encode("ascii")
        crc = zlib.crc32(prefix)
        with self._path(member).open("xb") as f:
            for part in parts:
                f.write(part)
                crc = zlib.crc32(part, crc)
        with self._path("receipt.txt").open("ab" if self._started else "xb") as f:
            f.write(prefix + f"{crc}\n".encode("ascii"))
        self._started = True

    def _save(self, stage, x):
        _check_array(stage, x)
        _require(
            x.ndim in (3, 4)
            and _dims(x.shape, x.ndim)
            and (
                (x.ndim == 3 and x.shape[2] == 3)
                or (x.ndim == 4 and x.shape[0] == 1 and (x.shape[1] == 3 or x.shape[3] == 3))
            ),
            "expected one three-channel image",
        )
        data = np.ascontiguousarray(x)
        header = io.BytesIO()
        np.lib.format.write_array_header_1_0(header, np.lib.format.header_data_from_array_1_0(data))
        self._write(stage + ".npy", header.getvalue(), data)

    def tensor(self, x, *, quantization=None):
        """Call immediately before the real model invocation, preserving dtype and layout."""
        if quantization is not None:
            q = _quantization(quantization, x)
        self._save("model_input", x)
        if quantization is not None:
            self._write("quantization.json", _encode(q))

    def image(self, stage, x):
        _require(
            stage in ("decoded", "resized", "letterbox")
            and isinstance(x, np.ndarray)
            and x.ndim == 3,
            "expected HWC and a known image stage",
        )
        if not self.input_only:
            self._save(stage, x)

    def geometry(self, resized_wh, pad_ltrb):
        _require(_dims(resized_wh, 2) and _dims(pad_ltrb, 4, 0), "invalid measured dimensions")
        if self.input_only:
            return
        geometry = dict(resized_wh=list(resized_wh), pad_ltrb=list(pad_ltrb), evidence="observed")
        self._write("geometry.json", _encode(geometry))
