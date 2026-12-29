"""C++17 CPU source checks, packed row and byte-for-byte live receipt oracles."""

import json
import os
import subprocess
import zlib
from pathlib import Path

import numpy as np
import pytest
from test_protocol import invoke, sha

ROOT = Path(__file__).resolve().parents[1]
NONCE = "e4" * 32
SOURCE = r"""
#include <pixelaudit.hpp>
#include <array>
#include <iostream>
#include <limits>
#include <numeric>
#include <string>
#if defined(__unix__) || defined(__APPLE__)
#include <sys/mman.h>
#include <unistd.h>
#endif

namespace pa = pixelaudit;

int main(int argc, char **argv) {
  if (argc != 2)
    return 2;
  const std::string mode = argv[1];
  constexpr auto huge = (std::numeric_limits<std::size_t>::max)();
  std::array<std::uint8_t, 120> raw{};
  std::iota(raw.begin(), raw.end(), 0);
  std::array<float, 36> x{};
  for (int i = 0; i < 36; ++i)
    x[i] = static_cast<float>(i - 13) / 16;
  x[13] = -0.f;
  const auto before = raw;
  const auto original = x;
  pa::Buffer image{pa::Memory::Cpu, pa::Dtype::U8, raw.data()+30, 60, 24};
  pa::Buffer tensor{pa::Memory::Cpu, pa::Dtype::F32, x.data(), sizeof(x), 16};
  if (mode == "good" || mode == "live") {
    pa::Buffer packed{pa::Memory::Cpu, pa::Dtype::U8, raw.data(), 36, 12};
    if (mode == "live") {
      pa::Live job;
      job.image("decoded", packed, 3, 4);
      job.image("resized", image, 3, 4);
      job.tensor(tensor, 3, 4);
    } else {
      pa::hwc_u8("decoded.npy", packed, 3, 4);
      pa::hwc_u8("resized.npy", image, 3, 4);
      pa::nchw_f32("model_input.npy", tensor, 3, 4);
      pa::hwc_u8("old-roi.npy", raw.data()+30, 3, 4, 24, 60);
      pa::nchw_f32("old-input.npy", x.data(), x.size(), 3, 4);
    }
    if (raw != before || x != original)
      return 3;
    // Synchronous snapshots survive source buffer reuse.
    raw.fill(0);
    x.fill(0);
    return 0;
  }
  const bool tensor_case = mode.rfind("tensor_", 0) == 0;
  auto b = tensor_case ? tensor : image;
  auto fault = tensor_case ? mode.substr(7) : mode;
  std::size_t h = 3, w = 4;
  if (fault == "default") b = {};
  else if (fault == "null") b.data = nullptr;
  else if (fault == "unknown_type") b.dtype = pa::Dtype::Unknown;
  else if (fault == "other_type") b.dtype = tensor_case ? pa::Dtype::U8 : pa::Dtype::F32;
  else if (fault == "empty") h = 0;
  else if (fault == "wide") w = 8193;
  else if (fault == "huge") w = huge;
  else if (fault == "short") --b.available_bytes;
  else if (fault == "capacity_wrap") b.available_bytes = huge;
  else if (fault == "zero_step") b.step_bytes = 0;
  else if (fault == "small_step") b.step_bytes = 11;
  else if (fault == "padded") b.step_bytes += sizeof(float);
  else if (fault == "wrap") b.step_bytes = huge;
  else if (fault == "last_row") { h = 1; b.step_bytes = huge; }
  else if (fault == "device" || fault == "unknown" || fault == "live_device") {
    b.memory = fault == "unknown" ? pa::Memory::Unknown : pa::Memory::Device;
#if defined(__unix__) || defined(__APPLE__)
    // A local inaccessible page represents the opaque address. Dereferencing
    // it is an error even for a single byte. No actual device is required.
    auto *guard = mmap(nullptr, static_cast<std::size_t>(getpagesize()), PROT_NONE,
                       MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    if (guard == MAP_FAILED)
      return 4;
    b.data = guard;
#endif
  } else if (fault != "existing") return 5;
  try {
    if (fault == "live_device") {
      pa::Live job;
      if (tensor_case) job.tensor(b, h, w);
      else job.image("decoded", b, h, w);
    } else if (tensor_case) pa::nchw_f32("bad.npy", b, h, w);
    else pa::hwc_u8("bad.npy", b, h, w);
  } catch (const std::runtime_error &e) {
    std::cout << e.what();
    return 0;
  }
  return 6;
}
"""


@pytest.fixture(scope="module")
def writer(tmp_path_factory):
    directory = tmp_path_factory.mktemp("cpp")
    src = directory / "source.cpp"
    src.write_text(SOURCE)
    exe = directory / "cpu"
    subprocess.run(
        [
            os.getenv("CXX", "c++"),
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            ROOT / "adapters" / "cpp",
            src,
            "-o",
            exe,
        ],
        check=True,
        timeout=60,
    )
    return exe


def run(exe, root, mode):
    job = dict(
        os.environ,
        PIXELAUDIT_INPUT=str(ROOT / "tests" / "golden" / "bands-719.png"),
        PIXELAUDIT_OUTPUT=str(root),
        PIXELAUDIT_CASE="guard",
        PIXELAUDIT_CHALLENGE=NONCE,
    )
    proc = subprocess.run(
        [exe, mode], cwd=root, env=job, capture_output=True, text=True, timeout=15, check=True
    )
    assert not proc.stderr
    return proc.stdout


@pytest.mark.parametrize("mode", ["good", "live"])
def test_checked_cpu_and_live_receipts(tmp_path, writer, mode):
    assert not run(writer, tmp_path, mode)
    raw = np.arange(120, dtype=np.uint8)
    x = (np.arange(36, dtype="<f4") - 13) / 16
    x[13] = -0.0
    expected = {
        "decoded.npy": raw[:36].reshape(3, 4, 3),
        "resized.npy": raw.reshape(5, 8, 3)[1:4, 2:6],
        "model_input.npy": x.reshape(1, 3, 3, 4),
    }
    receipt = bytearray()
    for name, wanted in expected.items():
        path = tmp_path / (f"{NONCE}.{name}" if mode == "live" else name)
        actual = np.load(path, allow_pickle=False)
        assert actual.shape == wanted.shape
        assert actual.dtype.str == wanted.dtype.str
        assert actual.tobytes() == wanted.tobytes()
        prefix = f"pixelaudit.live/2 {NONCE} guard {name} ".encode()
        receipt.extend(prefix + f"{zlib.crc32(prefix + path.read_bytes())}\n".encode())
    if mode == "live":
        assert (tmp_path / f"{NONCE}.receipt.txt").read_bytes() == receipt
    else:
        assert (tmp_path / "old-roi.npy").read_bytes() == (tmp_path / "resized.npy").read_bytes()
        assert (tmp_path / "old-input.npy").read_bytes() == (
            tmp_path / "model_input.npy"
        ).read_bytes()


@pytest.mark.parametrize("prefix", ["", "tensor_"], ids=["hwc", "nchw"])
@pytest.mark.parametrize(
    "fault,expected",
    [
        ("device", "confirmed readable CPU"),
        ("unknown", "confirmed readable CPU"),
        ("default", "confirmed readable CPU"),
        ("live_device", "confirmed readable CPU"),
        ("null", "null CPU buffer"),
        ("unknown_type", "expected"),
        ("other_type", "expected"),
        ("empty", "dimensions"),
        ("wide", "dimensions"),
        ("huge", "dimensions"),
        ("short", "truncated"),
        ("capacity_wrap", "overflows"),
        ("zero_step", ("host buffer", "contiguous")),
        ("small_step", ("host buffer", "contiguous")),
        ("wrap", ("overflowing", "contiguous")),
        ("last_row", ("overflows", "contiguous")),
        ("existing", "cannot create new snapshot"),
    ],
)
def test_reject_before_snapshot(tmp_path, writer, prefix, fault, expected):
    if fault == "existing":
        (tmp_path / "bad.npy").write_bytes(b"preserve")
    error = run(writer, tmp_path, prefix + fault)
    if isinstance(expected, tuple):
        expected = expected[bool(prefix)]
    assert expected in error
    files = {file.name: file.read_bytes() for file in tmp_path.iterdir()}
    assert files == ({"bad.npy": b"preserve"} if fault == "existing" else {})


def test_reject_nchw_padding(tmp_path, writer):
    assert "contiguous" in run(writer, tmp_path, "tensor_padded")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "original,checked,dtype",
    [("old-roi.npy", "resized.npy", "|u1"), ("old-input.npy", "model_input.npy", "<f4")],
)
def test_original_and_checked_snapshots_bind_raw_npy_bytes(
    tmp_path, writer, original, checked, dtype
):
    assert not run(writer, tmp_path, "good")
    p = invoke(0, "diff", original, checked, "--answer=3", cwd=tmp_path)
    doc = json.loads(p.stdout)
    assert doc["numeric"]["relation"] == "EQUAL"
    for side, name in (("ref", original), ("cand", checked)):
        assert doc[side]["sha256"] == sha((tmp_path / name).read_bytes())
        assert doc[side]["dtype"] == dtype
