"""Cross-check the writers using independent NumPy reads."""

import hashlib
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/python"))
from bin_to_npy import convert
from pixelaudit_capture import Capture

PNG = (ROOT / "tests/golden/bands-719.png").read_bytes()


def capture(d):
    suite = d / "suite.json"
    suite.write_text(
        json.dumps(
            dict(
                schema=1,
                kind="captured",
                suite_id="s",
                cases=[
                    dict(
                        id="q",
                        wh=[1280, 719],
                        source_sha256=hashlib.sha256(PNG).hexdigest(),
                    )
                ],
            )
        )
    )
    meta = dict(
        kind="captured",
        entry="model",
        name="test",
        version="1",
        platform="macOS-arm64",
        model_family="test",
        libraries=["numpy=2"],
        settings=["center=true"],
    )
    return Capture(d / "run", suite, "sample", meta)


def test_b19_b20_snapshot_views(tmp_path):
    pixels = np.arange(18 * 16 * 3, dtype=np.uint8).reshape(18, 16, 3)[15:3:-1, 14:1:-2, ::-1]
    tensor = np.arange(18 * 16 * 3, dtype="<f4").reshape(1, 3, 18, 16)[:, :, 1::2, ::-1]
    with capture(tmp_path) as out:
        with out.case("q", PNG):
            out.image("resized", pixels)
            out.tensor(tensor)
            want = [pixels.copy(), tensor.copy()]
            pixels.fill(0)
            tensor.fill(0)
    path = tmp_path / "run"
    manifest = json.loads((path / "run.json").read_text())
    for stage, x in zip(["resized", "model_input"], want, strict=True):
        meta = manifest["cases"][0]["stages"][stage]
        f = path / meta["file"]
        assert hashlib.sha256(f.read_bytes()).hexdigest() == meta["sha256"]
        np.testing.assert_array_equal(np.load(f, allow_pickle=False), x)
    with pytest.raises(ValueError):
        out.tensor(tensor)
    with pytest.raises(ValueError):
        capture(tmp_path)


@pytest.mark.parametrize(
    "action",
    [
        "wrong",
        "duplicate",
        "exception",
        "geometry",
        "missing",
        "fp16",
        "reenter",
        "secret",
        "collision",
        "caught",
    ],
)
def test_writer_never_commits_partial(tmp_path, action):
    with pytest.raises((ValueError, RuntimeError, FileExistsError)):
        with capture(tmp_path) as out:
            if action == "missing":
                return
            with out.case("q", PNG if action != "wrong" else b"x"):
                t = np.zeros((1, 3, 5, 7), dtype=np.float32)
                out.tensor(t)
                if action == "exception":
                    raise RuntimeError("interrupted upstream")
                if action == "duplicate":
                    out.tensor(t)
                if action == "fp16":
                    out.image("letterbox", np.zeros((2, 2, 3), np.float16))
                if action == "caught":
                    with pytest.raises(ValueError):
                        out.tensor(t)
                if action == "geometry":
                    out.image("resized", np.zeros((3, 3, 3), np.uint8))
                    out.geometry([4, 3], [0] * 4)
                if action == "reenter":
                    with out.case("q", PNG):
                        pass
                if action == "secret":
                    from pixelaudit_capture import _producer

                    _producer(dict(out.run["producer"], settings=["token=xyz"]))
                if action == "collision":
                    (tmp_path / "run").mkdir()
    assert not (tmp_path / "run/run.json").exists()
    assert not list(tmp_path.glob(".capture-*"))


def test_bin_requires_strides_and_endian(tmp_path):
    src = tmp_path / "x.bin"
    dest = tmp_path / "x.npy"
    x = np.arange(30, dtype=">f4").reshape(2, 5, 3)
    src.write_bytes(b"1234" + x.tobytes())
    convert(src, dest, [2, 4, 3], "HWC", "f32", "big", [60, 12, 4], 4, 12)
    saved = np.load(dest, allow_pickle=False)
    assert saved.dtype.str == "<f4"
    np.testing.assert_array_equal(saved, x[:, :4, :])
    with pytest.raises(ValueError):
        convert(src, dest, [2, 4, 3], "HWC", "f32", "big", [48, 12, 4], 4, 12)
    with pytest.raises(FileExistsError):
        convert(src, dest, [2, 4, 3], "HWC", "f32", "big", [60, 12, 4], 4, 12)


def test_cpp_cpu_and_disabled_macros(tmp_path):
    exe = tmp_path / "test"
    subprocess.run(
        [
            os.getenv("CXX", "c++"),
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            ROOT / "adapters/cpp",
            ROOT / "tests/writer.cpp",
            "-o",
            exe,
        ],
        check=True,
    )
    subprocess.run([exe], cwd=tmp_path, check=True)
    x = np.arange(120, dtype=np.uint8).reshape(5, 8, 3)
    np.testing.assert_array_equal(np.load(tmp_path / "roi.npy"), x[1:4, 2:6, :])
    np.testing.assert_array_equal(
        np.load(tmp_path / "input.npy"),
        np.arange(18, dtype=np.float32).reshape(1, 3, 2, 3),
    )


def test_cpp_live_receipts_bind_packed_rows_headers_and_geometry(tmp_path):
    # Write the model before the optional evidence. Images span more than
    # one CRC buffer and contain padding that must not end up in the file.
    exe = tmp_path / "writer"
    source = tmp_path / "writer.cpp"
    source.write_text("""
#include <pixelaudit.hpp>
#include <vector>
int main() {
  constexpr std::size_t h=32, w=180, stride=3*w+5;
  std::vector<float> x(h*w*3, 0.25f);
  std::vector<std::uint8_t> img(h*stride, 255);
  for (std::size_t y=0; y<h; ++y)
    for (std::size_t i=0; i<w*3; ++i) img[y*stride+i]=y;
  pixelaudit::Live job;
  job.tensor(x.data(), x.size(), h, w);
  job.geometry(w,h,0,0,0,0);
  for (auto stage: {"decoded", "resized", "letterbox"})
    job.image(stage, img.data(), h,w,stride,img.size());
}
""")
    subprocess.run(
        [os.getenv("CXX", "c++"), "-std=c++17", "-I", ROOT / "adapters/cpp", source, "-o", exe],
        check=True,
    )
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    nonce = "f7" * 32
    png = tmp_path / "source.png"
    png.write_bytes(PNG)
    subprocess.run(
        [exe],
        env={
            **os.environ,
            "PIXELAUDIT_INPUT": str(png),
            "PIXELAUDIT_OUTPUT": str(snapshots),
            "PIXELAUDIT_CASE": "packed",
            "PIXELAUDIT_CHALLENGE": nonce,
        },
        check=True,
    )
    expected = []
    for member in (
        "model_input.npy",
        "geometry.json",
        "decoded.npy",
        "resized.npy",
        "letterbox.npy",
    ):
        path = snapshots / f"{nonce}.{member}"
        prefix = f"pixelaudit.live/2 {nonce} packed {member} ".encode()
        expected.append(prefix + f"{zlib.crc32(prefix + path.read_bytes())}\n".encode())
        if member in {"decoded.npy", "resized.npy", "letterbox.npy"}:
            rows = np.arange(32, dtype=np.uint8)[:, None, None]
            np.testing.assert_array_equal(np.load(path), np.broadcast_to(rows, (32, 180, 3)))
    assert (snapshots / f"{nonce}.receipt.txt").read_bytes() == b"".join(expected)


@pytest.mark.parametrize(
    "fault", ["none", "wrong_source", "extra", "derived", "invalid", "trailing", "link"]
)
def test_offline_pack(tmp_path, fault):
    import shutil

    from pack import pack
    from test_protocol import invoke

    imgs = tmp_path / "images"
    imgs.mkdir()
    (imgs / "in.png").write_bytes(PNG)
    suite = tmp_path / "spec"
    invoke(0, "init", "--images", imgs, "--out", suite)
    manifest = suite / "suite.json"
    key = json.loads(manifest.read_bytes())["cases"][0]["id"]
    folder = tmp_path / "snap" / key
    shutil.copytree(ROOT / "tests/golden/A/data", folder)
    (folder / "source.png").write_bytes(PNG if fault != "wrong_source" else b"x")
    (folder / "geometry.json").write_text(
        json.dumps(
            dict(
                resized_wh=[640, 360],
                pad_ltrb=[0, 140, 0, 140],
                evidence="derived" if fault == "derived" else "observed",
            )
        )
    )
    if fault == "extra":
        (folder / "bad.txt").touch()
    if fault == "invalid":
        np.save(folder / "model_input.npy", np.zeros((1, 3, 4, 5), np.float16))
    if fault == "trailing":
        with (folder / "decoded.npy").open("ab") as f:
            f.write(b"X")
    if fault == "link":
        (folder / "decoded.npy").unlink()
        (folder / "decoded.npy").symlink_to(ROOT / "tests/golden/A/data/decoded.npy")

    def collect(name):
        pack(
            manifest,
            tmp_path / "snap",
            ROOT / "adapters/cpp/producer.example.json",
            name,
            tmp_path / name,
            "NCHW",
            "RGB",
            "BGR",
        )

    if fault == "none":
        collect("one")
        collect("two")
        invoke(
            0,
            "compare",
            "--suite",
            manifest,
            "--policy",
            suite / "full.json",
            "--ref",
            tmp_path / "one",
            "--cand",
            tmp_path / "two",
            "--out",
            tmp_path / "ok",
        )
    else:
        with pytest.raises(ValueError):
            collect("bad")
        assert not (tmp_path / "bad").exists()
