"""Capture equivalent normalized FP32 inputs from independent C++ and Python producers."""

import os
import shlex
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image
from test_live import ENV, LOCAL, REV
from test_policy_inputs import reread
from test_previews import view
from test_protocol import ROOT, invoke, load, sha, validate, write

from integration.public.preview import unpack

PRODUCER = r"""
#include <pixelaudit.hpp>
#include <png.h>
#include <algorithm>
#include <iostream>
#include <vector>

int main(int argc, char **argv) try {
  if (argc == 2) {
    // An explicitly named NHWC writer must have the same byte-span checks as NCHW.
    std::vector<float> x(45);
    using namespace pixelaudit;
    Buffer b{Memory::Cpu, Dtype::F32, x.data(), 180, 60};
    const std::string mode = argv[1];
    if (mode == "short") b.available_bytes--;
    if (mode == "padding") b.step_bytes += 4;
    if (mode == "unknown") b.memory = Memory::Unknown;
    if (mode == "wrong") b.dtype = Dtype::U8;
    if (mode == "device") b.memory = Memory::Device;
    if (mode == "count") nhwc_f32("bad.npy", x.data(), 44, 3, 5);
    if (mode == "valid") nhwc_f32("good.npy", x.data(), x.size(), 3, 5);
    else nhwc_f32("bad.npy", b, 3, 5);
    return 0;
  }
  pixelaudit::Live job;
  png_image src{};
  src.version = PNG_IMAGE_VERSION;
  if (!png_image_begin_read_from_file(&src, job.input.c_str())) return 2;
  src.format = PNG_FORMAT_RGB;
  const std::size_t h = src.height, w = src.width, n = h * w;
  std::vector<std::uint8_t> rgb(PNG_IMAGE_SIZE(src)), bgr(3 * n);
  if (!png_image_finish_read(&src, nullptr, rgb.data(), 0, nullptr)) return 2;
  png_image_free(&src);
  const bool interleaved = std::getenv("TEST_INTERLEAVED");
  std::vector<float> input(3 * n);
  for (std::size_t p = 0; p < n; ++p)
    for (std::size_t c = 0; c < 3; ++c) {
      bgr[3*p+c] = rgb[3*p+2-c];
      input[interleaved ? (3*p+c) : (c*n+p)] = (rgb[3*p+c] - 128) / 64.0f;
    }
  job.image("decoded", bgr.data(), h, w, w*3, bgr.size());
  job.image("letterbox", bgr.data(), h, w, w*3, bgr.size());
  job.geometry(w, h, 0, 0, 0, 0);
  if (std::getenv("TEST_CHANGE")) input.back() += 1.f;
  if (interleaved) {
    pixelaudit::Buffer b{pixelaudit::Memory::Cpu, pixelaudit::Dtype::F32, input.data(),
                         input.size()*sizeof(float), w*3*sizeof(float)};
    job.tensor_nhwc(b, h, w);
  } else {
    job.tensor(input.data(), input.size(), h, w);
  }
  return 0;
} catch (const std::exception &e) {
  std::cerr << e.what();
  return 2;
}
"""


@pytest.fixture(scope="module")
def producers(tmp_path_factory):
    folder = tmp_path_factory.mktemp("adapters")
    cpp = folder / "candidate"
    flags = shlex.split(
        subprocess.check_output(["pkg-config", "--cflags", "--libs", "libpng"], text=True)
    )
    subprocess.run(
        [
            os.environ.get("CXX", "c++"),
            "-std=c++17",
            "-Werror",
            "-Wall",
            "-Wextra",
            "-I",
            str(ROOT / "adapters/cpp"),
            "-x",
            "c++",
            "-",
            "-o",
            cpp,
            *flags,
        ],
        text=True,
        input=PRODUCER,
        check=True,
        timeout=60,
    )
    py = folder / "reference"
    py.write_text(f"""#!/usr/bin/env python3
import sys, os
sys.path.insert(0, {str(ROOT / "adapters/python")!r})
from pixelaudit_capture import Live
import numpy as np
from PIL import Image

job = Live()
with Image.open(job.input) as src:
    rgb = np.asarray(src.convert("RGB"))
job.image("decoded", rgb[:, :, ::-1])
job.image("letterbox", rgb[:, :, ::-1])
job.geometry([rgb.shape[1], rgb.shape[0]], [0, 0, 0, 0])
raw = (rgb.astype("<f4") - 128) / 64
job.tensor(raw[None] if "TEST_INTERLEAVED" in os.environ else raw.transpose(2, 0, 1)[None])
""")
    py.chmod(0o755)
    return py, cpp


@pytest.mark.parametrize(
    "fault", ["short", "padding", "unknown", "device", "wrong", "count", "valid"]
)
def test_interleaved_memory_checks(tmp_path, producers, fault):
    _, cpp = producers
    res = subprocess.run([cpp, fault], capture_output=True, cwd=tmp_path, timeout=15)
    if fault == "valid":
        assert res.returncode == 0
        assert np.load(tmp_path / "good.npy", allow_pickle=False).shape == (1, 3, 5, 3)
    else:
        assert res.returncode == 2 and res.stderr
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("layout,wh", [("NHWC", (5, 3)), ("NCHW", (3, 5))])
@pytest.mark.parametrize("mode", ["input", "full"])
def test_real_producers_and_live_recheck(tmp_path, producers, layout, wh, mode):
    py, cpp = producers
    w, h = wh
    env = dict(LOCAL)
    if layout == "NHWC":
        env["TEST_INTERLEAVED"] = "yes"
    images = tmp_path / "images"
    images.mkdir()
    raw = np.arange(w * h * 3, dtype="u1").reshape(h, w, 3)
    Image.fromarray(raw).save(images / "frame.png")
    spec = tmp_path / "spec"
    invoke(0, "init", "--images", images, "--width", w, "--height", h, "-o", spec, env=env)
    suite = spec / "suite.json"
    id_ = load(suite)["cases"][0]["id"]
    records = tmp_path / "records"
    originals = records / "originals"
    originals.mkdir(parents=True)
    shutil.copyfile(images / "frame.png", originals / f"{id_}.png")
    shutil.copyfile(suite, records / "suite.json")
    policy = load(spec / f"{mode}.json")
    policy.update(
        schema=2, model_input=dict(dtype="<f4", layout=layout, channels="RGB", value_range=[-3, 3])
    )
    write(records / "policy.json", policy)
    expected = (raw.astype("<f4") - 128) / 64
    expected = expected[None] if layout == "NHWC" else expected.transpose(2, 0, 1)[None]
    capture = ("--suite", suite, "--images", images, "--layout", layout.lower())
    for name, program in [("reference", py), ("candidate", cpp), ("previous", cpp)]:
        folder = records / name
        invoke(
            0,
            "capture",
            *capture,
            "--program",
            program,
            "-o",
            folder,
            env=env | ({"TEST_CHANGE": "yes"} if name == "previous" else {}),
        )
        run = load(folder / "run.json")
        validate("run", run)
        stages = run["cases"][0]["stages"]
        assert "resized" not in stages
        claim = stages["model_input"]
        assert claim["layout"] == layout and claim["shape"] == [1, 3, 5, 3]
        array = np.load(folder / claim["file"], allow_pickle=False)
        wanted = expected.copy()
        if name == "previous":
            wanted.flat[-1] += 1
        assert array.tobytes() == wanted.tobytes()

    out = tmp_path / "report"
    invoke(
        0,
        "recheck",
        "--batch",
        records,
        "--previous-run",
        records / "previous",
        "--preview",
        "local",
        "-o",
        out,
        env=env,
    )
    reread(out, 0, out / "previous.json")
    report = load(out / "report.json")
    validate("report-v2", report)
    assert report["originals"]["cases"][0]["suite_match"] is True
    old = load(out / "previous.json")
    assert old["status"] == "DIFF"
    stages = old["cases"][0]["stages"]
    assert stages["resized"]["status"] == "SKIP"
    assert stages["decoded"]["status"] == ("PASS" if mode == "full" else "SKIP")
    m = stages["model_input"]["metrics"]
    assert (m["different_pixels"], m["max_at_xyc"]) == (1, [w - 1, h - 1, 2])
    assert load(out / "changes.json")["cases"][0]["change"] == "resolved"
    values = view(out / "index.html")["items"][f"{id_}/model_input"]["pixels"]
    assert unpack(values) == expected.tobytes() * 2

    # Verify the exact executable and current revision, with live capture.
    job = tmp_path / "ci"
    invoke(
        0,
        "ci",
        *capture,
        "--ref",
        records / "reference",
        "--policy",
        records / "policy.json",
        "--program",
        cpp,
        "--program-sha256",
        sha(cpp.read_bytes()),
        "--revision",
        REV,
        "--job-id",
        "219.2.normalized",
        "-o",
        job,
        env=ENV | env,
    )
    bound = load(job / "build.json")
    assert bound["policy_sha256"] == sha((records / "policy.json").read_bytes())
    assert bound["report_sha256"] == sha((job / "report.json").read_bytes())
    assert load(job / "report.json")["status"] == "PASS"
