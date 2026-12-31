"""Raw numeric snapshots from two real decoders across the live and offline adapters."""

import json
import os
import shlex
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image
from test_adapters import PNG, capture
from test_live import ENV, LOCAL, REV
from test_policy_inputs import reread
from test_previews import view
from test_protocol import ROOT, invoke, load, sha, validate, write

from integration.public.preview import unpack

Q = {"scale": 0.125, "zero_point": -3}

CPP = r"""
#include <pixelaudit.hpp>
#include <array>
#include <png.h>
#include <iostream>
#include <vector>
using namespace pixelaudit;

// Exact x / 256 with four distinguished representable edge cases.
static std::uint16_t half(unsigned x) {
  if (!x) return 0;
  if (x == 1) return 0x8000;
  if (x == 2) return 1;
  if (x == 255) return 0xfbff;
  unsigned e = 0;
  while ((x >> (e+1)) != 0) ++e;
  return ((e+7)<<10) | ((x << (10-e)) & 1023);
}

int main(int argc, char **argv) try {
  const bool fp = std::getenv("USE_HALF");
  const bool hwc = std::getenv("INTERLEAVED");
  const auto dt = fp ? Dtype::F16 : Dtype::I8;
  const std::size_t width = fp ? 2 : 1;
  if (argc == 3) {
    // Make the capacity and stride legal for each writer. Only the source
    // dtype is invalid, so a rejection must not mask a size error.
    using Writer = void (*)(const std::string&, const Buffer&, std::size_t, std::size_t);
    struct Spec {Writer write; std::size_t stride;};
    const std::array<Spec, 6> writers{{
      {nchw_f32, 20}, {nhwc_f32, 60}, {nchw_f16, 10},
      {nhwc_f16, 30}, {nchw_i8, 5}, {nhwc_i8, 15}
    }};
    const auto &spec = writers.at(std::stoul(argv[1]));
    const std::array<Dtype, 5> types{Dtype::Unknown, Dtype::U8, Dtype::F32, Dtype::F16, Dtype::I8};
    std::array<unsigned char, 240> bytes{};
    Buffer b{Memory::Cpu, types.at(std::stoul(argv[2])), bytes.data(), bytes.size(), spec.stride};
    spec.write("unexpected.npy", b, 4, 5);
    return 0;
  }
  if (argc == 2) {
    const std::string action = argv[1];
    std::vector<unsigned char> data(60*width);
    Buffer b{Memory::Cpu, dt, data.data(), data.size(), 5*width};
    if (action == "short") --b.available_bytes;
    if (action == "step") ++b.step_bytes;
    if (action == "other") b.dtype = Dtype::F32;
    if (action == "device") b.memory = Memory::Device;
    if (action == "null") b.data = nullptr;
    if (fp) nchw_f16("snapshot.npy", b, 4, 5);
    else nchw_i8("snapshot.npy", b, 4, 5);
    return 0;
  }
  Live job;
  png_image im{};
  im.version = PNG_IMAGE_VERSION;
  if (!png_image_begin_read_from_file(&im, job.input.c_str())) return 3;
  im.format = PNG_FORMAT_RGB;
  const std::size_t h = im.height, w = im.width, n = h*w;
  std::vector<unsigned char> rgb(PNG_IMAGE_SIZE(im)), bgr(n*3);
  if (!png_image_finish_read(&im, nullptr, rgb.data(), 0, nullptr)) return 3;
  png_image_free(&im);
  std::vector<std::uint16_t> halves(n*3);
  std::vector<std::int8_t> codes(n*3);
  for (std::size_t i=0; i<n; ++i)
    for (std::size_t c=0; c<3; ++c) {
      const std::size_t dest = hwc ? i*3+c : c*n+i;
      const auto x = rgb[i*3+c];
      halves[dest] = half(x);
      codes[dest] = static_cast<std::int8_t>(int(x)-128);
      bgr[i*3+2-c] = x;
    }
  job.image("decoded", bgr.data(), h, w, w*3, bgr.size());
  job.image("letterbox", bgr.data(), h, w, w*3, bgr.size());
  job.geometry(w,h,0,0,0,0);
  if (std::getenv("CHANGE")) {
    halves.back() ^= 1;
    codes.back() ^= 1;
  }
  const void *data = fp ? static_cast<const void*>(halves.data()) : codes.data();
  Buffer b{Memory::Cpu, dt, data, 3*n*width, (hwc ? 3 : 1)*w*width};
  if (hwc) job.tensor_nhwc(b,h,w);
  else job.tensor(b,h,w);
  if (!fp) {
    if (std::getenv("BAD_SCALE")) job.quantization(0., 0);
    else if (std::getenv("BAD_ZERO")) job.quantization(1., 128u);
    else if (std::getenv("OVERFLOW")) job.quantization(1., -129);
    else job.quantization(0.125, std::int8_t(-3));
  }
  return 0;
} catch (const std::exception &e) {
  std::cerr << e.what();
  return 2;
}
"""


@pytest.fixture(scope="module")
def producers(tmp_path_factory):
    root = tmp_path_factory.mktemp("native")
    cpp = root / "typed"
    flags = shlex.split(
        subprocess.check_output(["pkg-config", "--cflags", "--libs", "libpng"], text=True)
    )
    subprocess.run(
        [
            os.environ.get("CXX", "c++"),
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            ROOT / "adapters/cpp",
            "-x",
            "c++",
            "-",
            "-o",
            cpp,
            *flags,
        ],
        text=True,
        input=CPP,
        check=True,
        timeout=60,
    )
    py = root / "raw_input"
    py.write_text(f"""#!/usr/bin/env python3
import sys, os
sys.path.insert(0, {str(ROOT / "adapters/python")!r})
from pixelaudit_capture import Live
from PIL import Image
import numpy as np
job = Live()
with Image.open(job.input) as img:
    a = np.asarray(img.convert("RGB"))
job.image("decoded", a[:,:,::-1])
job.image("letterbox", a[:,:,::-1])
job.geometry([a.shape[1],a.shape[0]], [0]*4)
q = None
if "USE_HALF" in os.environ:
    x = (a.astype("f4") / 256).astype("<f2")
    x[a == 1] = -0.0
    x[a == 2] = 2.0**-24
    x[a == 255] = -65504
else:
    x = (a.astype("i2") - 128).astype("i1")
    q = {Q!r}
job.tensor(x[None] if "INTERLEAVED" in os.environ else x.transpose(2,0,1)[None], quantization=q)
if "REPLACE" in os.environ:
    job._path("quantization.json").write_text('{{"zero_point":0,"scale":0.125}}')
""")
    py.chmod(0o755)
    return py, cpp


@pytest.mark.parametrize("half", [True, False])
@pytest.mark.parametrize("action", ["short", "step", "device", "other", "null", "valid"])
def test_cpp_bounds(producers, tmp_path, action, half):
    _, cpp = producers
    r = subprocess.run(
        [cpp, action],
        cwd=tmp_path,
        capture_output=True,
        env=LOCAL | ({"USE_HALF": "1"} if half else {}),
        timeout=10,
    )
    if action == "valid":
        assert r.returncode == 0
        arr = np.load(tmp_path / "snapshot.npy")
        assert arr.dtype.str == ("<f2" if half else "|i1") and arr.shape == (1, 3, 4, 5)
    else:
        assert r.returncode == 2 and r.stderr and not list(tmp_path.iterdir())


@pytest.mark.parametrize("layout", ["nchw", "nhwc"])
@pytest.mark.parametrize("expected", ["FP32", "binary16", "signed INT8"])
def test_typed_writer_rejects_every_other_dtype(tmp_path, producers, layout, expected):
    _, cpp = producers
    types = ["FP32", "binary16", "signed INT8"]
    writer = 2 * types.index(expected) + (layout == "nhwc")
    for index, actual in enumerate(["unknown", "uint8", *types]):
        if actual == expected:
            continue
        result = subprocess.run(
            [cpp, str(writer), str(index)], cwd=tmp_path, capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 2, actual
        assert result.stderr == f"expected {expected} tensor", actual
        assert not list(tmp_path.iterdir()), actual


def create(tmp_path, ext="png"):
    images = tmp_path / "images"
    images.mkdir()
    source = images / ("frame." + ext)
    raw = np.arange(7 * 13 * 3, dtype=np.uint8).reshape(7, 13, 3)
    Image.fromarray(raw).save(source)
    spec = tmp_path / "spec"
    invoke(0, "init", "--images", images, "--width", 13, "--height", 7, "-o", spec, env=LOCAL)
    suite = spec / "suite.json"
    key = load(suite)["cases"][0]["id"]
    return source, suite, key


@pytest.mark.parametrize("layout", ["NHWC", "NCHW"])
@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
def test_pair_of_producers_recheck_and_ci(tmp_path, producers, layout, dtype):
    py, cpp = producers
    source, suite, key = create(tmp_path)
    env = dict(LOCAL)
    if dtype == "<f2":
        env["USE_HALF"] = "1"
    if layout == "NHWC":
        env["INTERLEAVED"] = "1"
    batch = tmp_path / "batch"
    (batch / "originals").mkdir(parents=True)
    shutil.copyfile(source, batch / "originals" / (key + ".png"))
    shutil.copyfile(suite, batch / "suite.json")
    policy = load(suite.parent / "full.json")
    rule = {"layout": layout, "channels": "RGB", "dtype": dtype, "value_range": [-65504, 65504]}
    if dtype == "|i1":
        rule.update(quantization=Q, value_range=[-128, 127])
    policy.update(schema=2, atol=0, rtol=0, model_input=rule)
    write(batch / "policy.json", policy)
    args = ("--suite", suite, "--images", source.parent, "--layout", layout.lower())
    tensors = {}
    for name, exe in [("reference", py), ("previous", cpp), ("candidate", cpp)]:
        path = batch / name
        invoke(
            0,
            "capture",
            *args,
            "--program",
            exe,
            "-o",
            path,
            env=env | ({"CHANGE": "1"} if name == "previous" else {}),
        )
        run = load(path / "run.json")
        validate("run", run)
        m = run["cases"][0]["stages"]["model_input"]
        assert m["dtype"] == dtype and m["layout"] == layout
        assert m.get("quantization") == rule.get("quantization")
        arr = np.load(path / m["file"], allow_pickle=False)
        assert arr.dtype.str == dtype and list(arr.shape) == m["shape"]
        tensors[name] = arr
    x = tensors["reference"]
    assert x.tobytes() == tensors["candidate"].tobytes() != tensors["previous"].tobytes()
    if dtype == "<f2":
        assert -65504 in x and 2**-24 in x and 0x8000 in x.view("<u2")
    else:
        assert x.min() == -128 and x.max() == 127
    out = tmp_path / "out"
    invoke(
        0,
        "recheck",
        "--batch",
        batch,
        "--previous-run",
        batch / "previous",
        "--preview",
        "local",
        "-o",
        out,
        env=env,
    )
    reread(out, 0, out / "previous.json")
    for name, status in [("previous", "DIFF"), ("report", "PASS")]:
        report = load(out / (name + ".json"))
        validate("report-v2", report)
        assert report["status"] == status
        d = report["cases"][0]["stages"]["model_input"]
        assert d["observed_dtypes"] == [dtype, dtype]
        assert d["metrics"]["different_pixels"] == int(name == "previous")
        if dtype == "|i1":
            assert d["quantization"]["dequantized_max_abs"] == int(name == "previous") * Q["scale"]
    assert load(out / "changes.json")["cases"][0]["change"] == "resolved"
    data = view(out / "index.html")["items"][f"{key}/model_input"]["pixels"]
    assert unpack(data) == x.tobytes() * 2
    ci = tmp_path / "ci"
    invoke(
        0,
        "ci",
        *args,
        "--ref",
        batch / "reference",
        "--policy",
        batch / "policy.json",
        "--program",
        cpp,
        "--program-sha256",
        sha(cpp.read_bytes()),
        "--revision",
        REV,
        "--job-id",
        "219.2.typed",
        "-o",
        ci,
        env=env | ENV,
    )
    assert load(ci / "build.json")["report_sha256"] == sha((ci / "report.json").read_bytes())
    assert load(ci / "report.json")["status"] == "PASS"


@pytest.mark.parametrize("fault", ["BAD_SCALE", "BAD_ZERO", "OVERFLOW", "REPLACE"])
def test_bad_metadata_or_replaced_after_capture(tmp_path, producers, fault):
    py, cpp = producers
    source, suite, _ = create(tmp_path)
    out = tmp_path / "run"
    p = invoke(
        2,
        "capture",
        "--suite",
        suite,
        "--images",
        source.parent,
        "--program",
        py if fault == "REPLACE" else cpp,
        "-o",
        out,
        env=LOCAL | {fault: "1"},
    )
    assert not out.exists()
    if fault == "REPLACE":
        assert b"HASH" in p.stderr


@pytest.mark.parametrize(
    "bad",
    [
        {"scale": True, "zero_point": 0},
        {"scale": 2.0, "zero_point": -129},
        {"scale": 1.0, "zero_point": 1.5},
        {"scale": float("inf"), "zero_point": -1},
        {"scale": [0.2], "zero_point": 0},
        {"scale": 0.25, "zero_point": 0, "axis": 1},
        {"scale": 0.25},
    ],
)
def test_python_capture_refuses_malformed_parameters(tmp_path, bad):
    with pytest.raises(ValueError):
        with capture(tmp_path) as writer:
            with writer.case("q", PNG):
                writer.tensor(np.zeros((1, 3, 4, 5), dtype="i1"), quantization=bad)
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("dtype", ["<f2", "|i1"])
@pytest.mark.parametrize("jpeg", [True, False])
def test_offline_pack_native_and_capture(tmp_path, dtype, jpeg):
    from pack import pack
    from pixelaudit_capture import Capture

    source, suite, key = create(tmp_path, "jpg" if jpeg else "png")
    folder = tmp_path / "snap" / key
    folder.mkdir(parents=True)
    shutil.copyfile(source, folder / ("source" + source.suffix))
    x = np.zeros((1, 3, 4, 5), dtype=dtype)
    x[0, 1, 3, 2] = -128
    np.save(folder / "model_input.npy", x)
    q = Q if dtype == "|i1" else None
    if q:
        write(folder / "quantization.json", q)
    producer = ROOT / "adapters/cpp/producer.example.json"
    pack(suite, folder.parent, producer, "cpp", tmp_path / "cpp", "NCHW", "RGB", "BGR")
    with Capture(tmp_path / "py", suite, "py", load(producer)) as writer:
        with writer.case(key, source.read_bytes()):
            writer.tensor(x, quantization=q)
    for name in ("py", "cpp"):
        root = tmp_path / name
        run = load(root / "run.json")
        validate("run", run)
        m = run["cases"][0]["stages"]["model_input"]
        assert m["dtype"] == dtype and m.get("quantization") == q
        assert np.load(root / m["file"]).tobytes() == x.tobytes()
    (folder / "quantization.json").write_text(json.dumps({"scale": 1, "zero_point": 300}))
    with pytest.raises(ValueError):
        pack(suite, folder.parent, producer, "bad", tmp_path / "bad", "NCHW", "RGB", "BGR")
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize("kind,dtype,endian", [("i8", "|i1", "none"), ("f16", "<f2", "little")])
def test_explicit_binary_conversion_preserves_storage(tmp_path, kind, dtype, endian):
    from bin_to_npy import convert

    src = tmp_path / "values.bin"
    dest = tmp_path / "values.npy"
    payload = np.arange(1 * 3 * 6 * 7, dtype=dtype).reshape(1, 3, 6, 7)
    if kind == "f16":
        payload.view("<u2")[0, 0, 0, :] = [0x7C01, 0xFE22, 0x8000, 0x0001, 0x7BFF, 0xFFFF, 0x0000]
    else:
        payload[0, 0, 0, :] = [-128, -1, 127, 0, 1, -3, 4]
    src.write_bytes(b"raw" + payload.tobytes())
    roi = payload[:, :, :, :5]
    convert(src, dest, roi.shape, "NCHW", kind, endian, roi.strides, 3, 2 * roi.itemsize)
    saved = np.load(dest, allow_pickle=False)
    assert saved.dtype.str == dtype and saved.tobytes() == roi.tobytes()
    with pytest.raises(ValueError):
        convert(
            src,
            tmp_path / "wrong.npy",
            roi.shape,
            "NCHW",
            kind,
            "big",
            roi.strides,
            3,
            2 * roi.itemsize,
        )
    assert not (tmp_path / "wrong.npy").exists()
