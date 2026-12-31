"""Generated inputs exercise original identity and actual decode evidence separately."""

import io

import numpy as np
import pytest
from PIL import Image
from test_live import LOCAL, producer
from test_protocol import Pair, invoke, load, sha, validate


def jpeg(progressive=False, orientation=None, mode="RGB"):
    ramp = np.arange(17 * 11 * 3, dtype=np.uint8).reshape(11, 17, 3)
    image = Image.fromarray(ramp).convert(mode)
    data = io.BytesIO()
    tags = Image.Exif()
    if orientation is not None:
        tags[274] = orientation
    image.save(data, "JPEG", progressive=progressive, quality=92, exif=tags if tags else b"")
    return data.getvalue()


def initialize(root, data, code=0, ext="jpg"):
    images = root / "photos"
    images.mkdir()
    path = images / ("source." + ext)
    path.write_bytes(data)
    result = invoke(
        code, "init", "--images", images, "--width", 17, "--height", 11, "-o", root / "spec"
    )
    assert path.read_bytes() == data
    if code:
        assert not (root / "spec").exists()
        return result.stderr
    spec = load(root / "spec/suite.json")
    validate("suite", spec)
    return spec


@pytest.mark.parametrize("orientation", [None, 1, 2, 3, 4, 5, 6, 7, 8])
@pytest.mark.parametrize("progressive", [False, True])
def test_jpeg_metadata_is_encoded_not_display_size(tmp_path, orientation, progressive):
    data = jpeg(progressive, orientation)
    spec = initialize(tmp_path, data, ext="JPeG" if progressive else "jpg")
    assert spec["schema"] == 2
    (row,) = spec["cases"]
    assert row["source_sha256"] == sha(data)
    assert row["wh"] == [17, 11]
    assert row["jpeg"] == dict(
        coding="progressive" if progressive else "baseline",
        encoded_wh=[17, 11],
        exif_orientation=orientation,
    )
    invoke(
        0, "preflight", "capture", "--images", "photos", "--suite", "spec/suite.json", cwd=tmp_path
    )


@pytest.mark.parametrize(
    "fault",
    [
        "cmyk",
        "gray",
        "truncated",
        "tail",
        "empty_scan",
        "dimensions",
        "precision",
        "exif_zero",
        "exif_repeated",
        "exif_overflow",
        "thumbnails_only",
        "extension",
    ],
)
def test_jpeg_refuses_invalid_or_ambiguous_evidence(tmp_path, fault):
    data = jpeg(orientation=6)
    if fault == "cmyk":
        data = jpeg(mode="CMYK")
    if fault == "gray":
        data = jpeg(mode="L")
    if fault == "truncated":
        data = data[:-1]
    if fault == "tail":
        data += b"extra\xff\xd9"
    if fault == "empty_scan":
        i = data.index(b"\xff\xda") + 2
        data = data[: i + int.from_bytes(data[i : i + 2], "big")] + b"\xff\xd9"
    if fault == "dimensions":
        i = data.index(b"\xff\xc0") + 5
        data = data[:i] + (8193).to_bytes(2, "big") + data[i + 2 :]
    if fault == "precision":
        i = data.index(b"\xff\xc0") + 4
        data = data[:i] + bytes([12]) + data[i + 1 :]
    if fault == "exif_zero":
        data = jpeg(orientation=0)
    if fault == "exif_repeated":
        i = data.index(b"\xff\xe1")
        data = data[:i] + data[i : i + 2 + int.from_bytes(data[i + 2 : i + 4], "big")] + data[i:]
    if fault == "exif_overflow":
        i = data.index(b"Exif\0\0") + 10
        data = data[:i] + b"\xff" * 4 + data[i + 4 :]
    if fault == "thumbnails_only":
        data = b"\xff\xd8\xff\xe1" + (len(data) + 2).to_bytes(2, "big") + data + b"\xff\xd9"
    error = initialize(tmp_path, data, 2, ext="png" if fault == "extension" else "jpg")
    assert (b"LIMIT" if fault == "dimensions" else b"SCHEMA") in error


def batch(p, data):
    spec = initialize(p.root, data)
    (row,) = spec["cases"]
    p.suite = spec
    p.ids = [row["id"]]
    for side in ("r", "c"):
        p.item(side).update(id=row["id"], source_sha256=sha(data))
        with Image.open(io.BytesIO(data)) as im:
            p.put(side, "decoded", np.asarray(im.convert("RGB"))[:, :, ::-1].copy())
    p.prepare()
    originals = p.root / "originals"
    originals.mkdir()
    path = originals / (row["id"] + ".jpg")
    path.write_bytes(data)
    return path


def audit(root, code, name="audit", old=None):
    args = ["recheck", "--previous", old] if old else ["compare"]
    invoke(
        code,
        *args,
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "--originals",
        "originals",
        "-o",
        name,
        cwd=root,
    )
    out = root / name
    report = load(out / "report.json")
    assert report["exit_code"] == code
    validate("report-v2", report)
    args = ["--previous", out / "previous.json"] if old else []
    invoke(code, "inspect", out, *args, cwd=root)
    return report["cases"][0], report["originals"]["cases"][0]


def test_same_jpeg_different_decoder_then_recheck(tmp_path):
    data = jpeg(True, 6)
    p = Pair(tmp_path, size=(17, 11))
    path = batch(p, data)
    pixels = np.load(p.root / "c" / p.item()["stages"]["decoded"]["file"])
    pixels[7, 8, 2] ^= 1
    p.put("c", "decoded", pixels)
    p.prepare()
    case, original = audit(tmp_path, 1)
    assert case["first_diff"] == "decoded"
    assert case["stages"]["decoded"]["metrics"]["different_pixels"] == 1
    assert case["jpeg"] == original["jpeg"] == p.suite["cases"][0]["jpeg"]
    assert original["jpeg_match"] and original["suite_match"] and original["decoded"]
    assert original["ref_match"] == original["cand_match"] == "MATCH"
    assert path.read_bytes() == data
    p.runs["c"]["run_id"] = "observed-fix"
    pixels[7, 8, 2] ^= 1
    p.put("c", "decoded", pixels)
    p.prepare()
    case, _ = audit(tmp_path, 0, "fixed", "audit/report.json")
    assert case["status"] == "PASS"
    assert load(tmp_path / "fixed/changes.json")["cases"][0]["change"] == "resolved"


@pytest.mark.parametrize("fault", ["source", "orientation", "invalid", "missing", "consumer"])
def test_jpeg_identity_cannot_be_inferred_from_equal_pixels(tmp_path, fault):
    data = jpeg(orientation=6)
    p = Pair(tmp_path, size=(17, 11))
    path = batch(p, data)
    if fault == "source":
        # An APP comment changes bytes without changing decoded pixels.
        path.write_bytes(data[:2] + b"\xff\xfe\x00\x04xx" + data[2:])
        with Image.open(path) as a, Image.open(io.BytesIO(data)) as b:
            np.testing.assert_array_equal(np.array(a), np.array(b))
        reason = "HASH_MISMATCH"
    if fault == "orientation":
        p.suite["cases"][0]["jpeg"]["exif_orientation"] = 2
        p.prepare()
        reason = "JPEG_MISMATCH"
    if fault == "invalid":
        path.write_bytes(data[:-1])
        reason = "INVALID_JPEG"
    if fault == "missing":
        path.rename(path.with_suffix(".png"))
        reason = "MISSING"
    if fault == "consumer":
        p.item()["source_sha256"] = sha(data + b"extra")
        p.prepare()
        reason = "SOURCE_MISMATCH"
    case, original = audit(tmp_path, 2)
    assert case["status"] == "INCOMPLETE"
    assert original["reason"] == reason
    assert case["stages"]["decoded"]["metrics"] is None


def test_live_jpeg_mixed_with_png(tmp_path):
    images = tmp_path / "photos"
    images.mkdir()
    (images / "one.jpeg").write_bytes(jpeg(True, 6))
    Image.new("RGB", (17, 11), "green").save(images / "two.png")
    program = producer(tmp_path, "decode")
    invoke(
        0,
        "pair",
        "--images",
        images,
        "--ref-program",
        program,
        "--cand-program",
        program,
        "--full",
        "--width",
        17,
        "--height",
        11,
        "-o",
        "live",
        cwd=tmp_path,
        env=LOCAL,
    )
    report = load(tmp_path / "live/report/report.json")
    validate("report", report)
    assert len(report["cases"]) == 2
    assert sum("jpeg" in c for c in report["cases"]) == 1
    assert all(c["stages"]["decoded"]["status"] == "PASS" for c in report["cases"])
    invoke(0, "inspect", "live/report", cwd=tmp_path)


@pytest.mark.parametrize("progressive", [False, True])
@pytest.mark.parametrize("missing", [1, 4, 8, None])
def test_truncated_scan_with_repaired_eoi(tmp_path, progressive, missing):
    data = jpeg(progressive, 6)
    i = data.rindex(b"\xff\xda") + 2
    start = i + int.from_bytes(data[i : i + 2], "big")
    end = start + 1 if missing is None else len(data) - 2 - missing
    assert start < end < len(data) - 2
    assert b"SCHEMA" in initialize(tmp_path, data[:end] + b"\xff\xd9", 2)


def test_little_endian_exif_is_read_without_exporting_unrelated_data(tmp_path):
    import struct

    data = jpeg()
    tiff = (
        b"II*\x00"
        + struct.pack("<IH", 8, 1)
        + struct.pack("<HHIHHI", 274, 3, 1, 8, 0, 0)
        + b"ProxyPrivate"
    )
    exif = b"Exif\0\0" + tiff
    data = data[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + data[2:]
    spec = initialize(tmp_path, data)
    assert spec["cases"][0]["jpeg"]["exif_orientation"] == 8
    assert b"ProxyPrivate" not in (tmp_path / "spec/suite.json").read_bytes()


@pytest.mark.parametrize("progressive", [False, True])
@pytest.mark.parametrize("subsampling", [0, 1, 2])
@pytest.mark.parametrize("restart", [0, 1])
def test_multiple_sampling_factors_and_restart_intervals(
    tmp_path, progressive, subsampling, restart
):
    rng = np.random.default_rng(921)
    raw = rng.integers(0, 256, (41, 35, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(raw).save(
        buf,
        "JPEG",
        quality=82,
        subsampling=subsampling,
        progressive=progressive,
        restart_marker_blocks=restart,
    )
    data = buf.getvalue()
    spec = initialize(tmp_path, data)
    assert spec["cases"][0]["jpeg"]["encoded_wh"] == [35, 41]
    if restart:
        assert b"\xff\xd0" in data
        damaged = data.replace(b"\xff\xd0", b"\xff\xd3", 1)
        child = tmp_path / "invalid"
        child.mkdir()
        assert b"SCHEMA" in initialize(child, damaged, 2)


def test_wrong_extension_duplicate_bytes_quarantines_only_bad_case(tmp_path):
    p = Pair(tmp_path, ids=("jpeg", "png"), size=(17, 11))
    data = jpeg(True, 2)
    p.suite["schema"] = 2
    p.suite["cases"][0].update(
        source_sha256=sha(data),
        jpeg=dict(coding="progressive", encoded_wh=[17, 11], exif_orientation=2),
    )
    for side in ("r", "c"):
        p.item(side)["source_sha256"] = sha(data)
    p.prepare()
    root = tmp_path / "originals"
    root.mkdir()
    for name in ("jpeg.jpg", "png.png"):
        (root / name).write_bytes(data)
    audit(tmp_path, 2)
    result = load(tmp_path / "audit/report.json")
    assert [c["status"] for c in result["cases"]] == ["PASS", "INCOMPLETE"]
    assert result["originals"]["cases"][1]["reason"] == "INVALID_PNG"


def test_standard_guide_names_the_original_format_before_confirmation(tmp_path):
    from test_v52_guide import guide

    folder = tmp_path / "records"
    sample = Pair(folder, size=(17, 11))
    path = batch(sample, jpeg(True, 6))
    for name, side in (("r", "reference"), ("c", "candidate")):
        (folder / name).rename(folder / side)
    out = tmp_path / "audit"
    before = path.read_bytes()
    transcript = guide(tmp_path, 0, 5, folder, out, "y")
    preview = transcript.split("确认执行")[0]
    assert "originals/<id>.jpg" in preview and "JPEG 1" in preview and "PNG 0" in preview
    assert path.read_bytes() == before
    assert load(out / "review.json")["originals"]["verified"] == 1
