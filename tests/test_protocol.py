"""Independent black-box protocol tests. No production code generates the expected decisions."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import zlib
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.getenv("PIXELAUDIT_BIN", ROOT / "target/release/pixelaudit")).resolve()
GOLD = ROOT / "tests/golden"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def write(p, obj):
    p.write_text(json.dumps(obj, allow_nan=False, indent=2) + "\n")
    return sha(p.read_bytes())


def load(path):
    return json.loads(path.read_bytes(), parse_constant=lambda k: pytest.fail(k))


def validate(name, obj):
    jsonschema.Draft202012Validator(load(ROOT / f"contracts/{name}.schema.json")).validate(obj)


def invoke(code, *args, cwd=None, env=None):
    p = subprocess.run([BIN, *map(str, args)], cwd=cwd, env=env, capture_output=True, timeout=30)
    assert p.returncode == code, (p.returncode, p.stderr.decode(), p.stdout[:200])
    return p


class Pair:
    def __init__(self, root, ids=("s-41",), size=(5, 4)):
        self.root = root
        self.n = 0
        self.w, self.h = size
        self.ids = ids
        self.suite = dict(
            schema=1,
            suite_id="signal",
            kind="captured",
            cases=[dict(id=s, source_sha256=sha(b"shared"), wh=size) for s in ids],
        )
        self.policy = dict(
            schema=1, policy_id="strict", target_wh=size, atol=1e-6, rtol=0, mode="full"
        )
        self.runs = {}
        for side in ("r", "c"):
            (root / side / "data").mkdir(parents=True)
            self.runs[side] = dict(
                schema=1,
                run_id=side,
                suite_sha256="",
                producer=dict(
                    name=f"tool.{side}",
                    kind="captured",
                    version="2",
                    platform="test-arm64",
                    entry="predict",
                    model_family="detector",
                    libraries=["opencv=4"],
                    settings=["center=true", "pad=114"],
                ),
                cases=[
                    dict(
                        id=s,
                        source_sha256=sha(b"shared"),
                        geometry=dict(resized_wh=size, pad_ltrb=[0] * 4, evidence="observed"),
                        stages={},
                    )
                    for s in ids
                ],
            )
            for s in ("decoded", "resized", "letterbox", "model_input"):
                self.put(side, s, self.tensor() if s == "model_input" else self.image())

    def image(self, fill=0):
        return np.full((self.h, self.w, 3), fill, dtype=np.uint8)

    def tensor(self, fill=0):
        return np.full((1, 3, self.h, self.w), fill, dtype="<f4")

    def item(self, side="c", index=0):
        return self.runs[side]["cases"][index]

    def put(self, side, stage, array, index=None, layout=None, channels=None):
        model = stage == "model_input"
        name = f"data/{stage}-{index}.npy"
        p = self.root / side / name
        np.save(p, array, allow_pickle=False)
        for case in self.runs[side]["cases"] if index is None else [self.item(side, index)]:
            case["stages"][stage] = dict(
                file=name,
                sha256=sha(p.read_bytes()),
                shape=list(array.shape),
                dtype=array.dtype.str,
                layout=layout or ("NCHW" if model else "HWC"),
                channels=channels or ("RGB" if model else "BGR"),
            )
        return p

    def prepare(self):
        suite_hash = write(self.root / "suite.json", self.suite)
        write(self.root / "policy.json", self.policy)
        for key, value in self.runs.items():
            value["suite_sha256"] = suite_hash
            write(self.root / key / "run.json", value)

    def check(
        self,
        code,
        *,
        old=None,
        invalid=False,
        prepare=True,
        out=None,
        html=False,
        env=None,
    ):
        if prepare:
            self.prepare()
        self.n += 1
        self.out = out or self.root / f"out{self.n}"
        action = ["compare"] if old is None else ["recheck", "--previous", old]
        result = invoke(
            code,
            *action,
            "--ref",
            "r",
            "--cand",
            "c",
            "--suite",
            "suite.json",
            "--policy",
            "policy.json",
            "--out",
            self.out,
            "--json",
            *(() if html else ("--no-html",)),
            cwd=self.root,
            env=env,
        )
        if invalid:
            assert not result.stdout
            if out is None:
                assert not self.out.exists()
            return result.stderr
        report = load(self.out / "report.json")
        assert result.stdout == (self.out / "report.json").read_bytes()
        assert (
            report["exit_code"] == code and report["status"] == ["PASS", "DIFF", "INCOMPLETE"][code]
        )
        if len(report["cases"]) <= 10:
            validate("report", report)
        if old:
            self.changes = load(self.out / "changes.json")
            validate("changes", self.changes)
            assert self.changes["previous_sha256"] == sha(old.read_bytes())
            assert self.changes["current_sha256"] == sha(result.stdout)
        return report["cases"]


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


def test_b01_b02_b21_pairing_and_error_precedence(tmp_path):
    p = Pair(tmp_path, ("z", "a"))
    p.runs["c"]["cases"].reverse()
    assert [c["id"] for c in p.check(0)] == ["a", "z"]
    p.put("c", "model_input", p.tensor(1), 0)
    del p.item(index=1)["stages"]["model_input"]
    a, z = p.check(2)
    assert (a["status"], a["final_input"], z["status"]) == (
        "DIFF",
        "DIFF",
        "INCOMPLETE",
    )
    assert z["errors"] == ["MISSING"]


def test_b03_source_mismatch(pair):
    pair.item()["source_sha256"] = sha(b"other")
    c = pair.check(2)[0]
    assert c["errors"] == ["SOURCE_MISMATCH"]
    assert all(stage["metrics"] is None for stage in c["stages"].values())


@pytest.mark.parametrize(
    "action",
    [
        "empty",
        "duplicate",
        "missing",
        "extra",
        "suite",
        "scope",
        "field",
        "key",
        "secret",
        "policy",
    ],
)
def test_b04_identity(pair, action):
    run = pair.runs["c"]
    if action == "empty":
        pair.suite["cases"].clear()
    if action == "duplicate":
        run["cases"] *= 2
    if action == "missing":
        run["cases"].clear()
    if action == "extra":
        run["cases"].append(dict(pair.item(), id="unknown"))
    if action == "scope":
        run["producer"]["kind"] = "synthetic"
    if action == "secret":
        run["producer"]["settings"] = ["secret=token"]
    if action == "field":
        run["atol"] = 1
    if action == "policy":
        pair.policy["rtol"] = -1
    pair.prepare()
    if action == "suite":
        with (pair.root / "suite.json").open("a") as f:
            f.write("\n")
    if action == "key":
        path = pair.root / "c/run.json"
        path.write_text(path.read_text().replace('"run_id":', '"run_id":"another","run_id":'))
    result = pair.check(2, invalid=action != "extra", prepare=False)
    if action == "extra":
        assert load(pair.out / "report.json")["errors"] == ["CASE_SET"]
    else:
        assert any(code in result for code in (b"CASE_SET", b"SCHEMA", b"HASH"))


@pytest.mark.parametrize(
    "action",
    [
        "tamper",
        "truncate",
        "extra",
        "symlink",
        "data_link",
        "escape",
        "absolute",
        "missing",
        "fortran",
        "fp16",
        "boolean",
        "object",
        "big",
        "header",
        "negative",
        "overflow",
        "nan_header",
        "two",
        "pipe",
    ],
)
def test_b05_b06_bad_files_on_skipped_stage(pair, action):
    pair.policy["mode"] = "input"
    meta = pair.item()["stages"]["decoded"]
    p = pair.root / "c" / meta["file"]
    b = p.read_bytes()
    if action == "tamper":
        p.write_bytes(b[:-1] + b"x")
    if action == "truncate":
        p.write_bytes(b[:-1])
    if action == "extra":
        p.write_bytes(b + b"x")
    if action == "two":
        p.write_bytes(b + b)
    if action == "symlink":
        p.unlink()
        p.symlink_to(pair.root / "r" / meta["file"])
    if action == "data_link":
        p.parent.rename(pair.root / "other")
        p.parent.symlink_to(pair.root / "other")
    if action == "escape":
        meta["file"] = "../r/" + meta["file"]
    if action == "absolute":
        meta["file"] = str(p)
    if action == "missing":
        p.unlink()
    if action == "fortran":
        np.save(p, np.asfortranarray(pair.image()))
    if action in ("fp16", "boolean", "big"):
        np.save(p, pair.image().astype(dict(fp16="<f2", boolean="?", big=">f4")[action]))
    if action == "object":
        p.write_bytes(b.replace(b"|u1", b"|O8"))
    if action == "header":
        meta["shape"] = [5, 4, 3]
    if action == "negative":
        p.write_bytes(b.replace(b"(4, 5", b"(-4,5"))
    if action == "nan_header":
        p.write_bytes(b.replace(b"4, 5, 3", b"nan,5,3"))
    if action == "overflow":
        p.write_bytes(b.replace(b"4, 5, 3", b"8192,8192,3").replace(b"     \n", b" \n"))
    if action == "pipe":
        p.unlink()
        os.mkfifo(p)
    if action not in ("pipe", "tamper", "missing"):
        meta["sha256"] = sha(p.read_bytes())
    c = pair.check(2)[0]
    assert c["final_input"] == ("INCOMPLETE" if action == "data_link" else "PASS")
    assert c["stages"]["decoded"]["metrics"] is None
    expected = (
        "HASH"
        if action == "tamper"
        else "UNSAFE_PATH"
        if action in ("symlink", "data_link", "absolute", "escape", "pipe")
        else "MISSING"
        if action == "missing"
        else "SCHEMA"
    )
    assert expected in c["errors"]


@pytest.mark.parametrize("mistake", ["NHWC", "BGR", "dtype", "size", "range", "both", "reference"])
def test_b07_b08_b09_b13_abi(pair, mistake):
    assert pair.check(0)[0]["final_input"] == "PASS"
    x = pair.tensor(0.5)
    if mistake == "NHWC":
        pair.put("c", "model_input", x.transpose(0, 2, 3, 1), layout="NHWC")
    if mistake == "BGR":
        pair.item()["stages"]["model_input"]["channels"] = "BGR"
    if mistake == "dtype":
        pair.put("c", "model_input", x.astype(np.uint8))
    if mistake == "size":
        pair.put("c", "model_input", x[:, :, :-1, :])
    if mistake in ("range", "both"):
        pair.put("c", "model_input", pair.tensor(255))
    if mistake in ("reference", "both"):
        pair.put("r", "model_input", pair.tensor(255))
    d = pair.check(1)[0]["stages"]["model_input"]
    code = (
        "SHAPE"
        if mistake == "size"
        else "RANGE"
        if mistake in ("range", "both", "reference")
        else "ABI"
    )
    assert code in d["codes"]
    assert (code in d["ref_codes"]) == (mistake in ("both", "reference"))
    assert (code in d["cand_codes"]) == (mistake != "reference")
    if mistake == "both":
        assert d["metrics"]["different_pixels"] == 0
    if mistake in ("NHWC", "size", "dtype"):
        assert d["metrics"] is None


def test_b10_b16_raw_pixels(tmp_path):
    p = Pair(tmp_path, size=(3, 1))
    x = np.eye(3, dtype=np.uint8)[None] * 255
    p.put("r", "resized", x)
    p.put("c", "resized", x[:, :, ::-1])
    c = p.check(1)[0]
    assert c["first_diff"] == "resized" and c["final_input"] == "PASS"
    m = c["stages"]["resized"]["metrics"]
    assert (
        m["different_elements"],
        m["different_pixels"],
        m["max_abs"],
        m["max_at_xyc"],
    ) == (4, 2, 255, [0, 0, 0])


def test_b11_exact_threshold_and_ref_relative(pair):
    pair.policy["atol"] = 0.125
    pair.put("c", "model_input", pair.tensor(0.125))
    m = pair.check(0)[0]["stages"]["model_input"]["metrics"]
    assert m["different_elements"] == 0 and m["max_abs"] == 0.125 and m["max_at_xyc"] == [0, 0, 0]
    pair.put("c", "model_input", pair.tensor(np.nextafter(np.float32(0.125), np.float32(1))))
    pair.check(1)
    pair.policy.update(atol=0, rtol=0.5)
    pair.put("r", "model_input", pair.tensor(0.5))
    pair.put("c", "model_input", pair.tensor(0.8))
    pair.check(1)
    pair.put("r", "model_input", pair.tensor(0.8))
    pair.put("c", "model_input", pair.tensor(0.5))
    pair.check(0)


@pytest.mark.parametrize("v", [np.nan, np.inf, -np.inf])
def test_b12_nonfinite(pair, v):
    for side in ("c", "r"):
        pair.put(side, "model_input", pair.tensor(v))
        d = pair.check(1)[0]["stages"]["model_input"]
        assert d["metrics"] is None and d["codes"] == ["NONFINITE"]


def test_b14_identical_gray_different_geometry(tmp_path):
    p = Pair(tmp_path, size=(8, 8))
    for side, top in [("c", 1), ("r", 2)]:
        p.put(side, "resized", p.image(114)[:5])
        p.put(side, "letterbox", p.image(114))
        p.item(side)["geometry"].update(resized_wh=[8, 5], pad_ltrb=[0, top, 0, 3 - top])
    c = p.check(1)[0]
    assert c["first_diff"] == "letterbox" and c["final_input"] == "PASS"
    assert c["stages"]["letterbox"]["codes"] == ["GEOMETRY"]
    assert c["stages"]["letterbox"]["metrics"]["max_abs"] == 0
    p.policy["mode"] = "input"
    assert p.check(0)[0]["ref_geometry"] is None


def test_b15_rounding(tmp_path):
    p = Pair(tmp_path, size=(6, 6))
    p.suite["cases"][0]["wh"] = [4, 3]
    for side, height in [("c", 5), ("r", 4)]:
        p.put(side, "decoded", p.image()[:3, :4])
        p.put(side, "resized", p.image()[:height])
        p.item(side)["geometry"].update(resized_wh=[6, height], pad_ltrb=[0, 5 - height, 0, 1])
    c = p.check(1)[0]
    assert c["first_diff"] == "resized" and c["last_match_before"] == "decoded"
    assert c["stages"]["resized"]["metrics"] is None


def test_b17_b18_b24_sparse_coverage(pair):
    c = pair.item()
    del c["stages"]["resized"]
    assert pair.check(0)[0]["stages"]["resized"]["status"] == "SKIP"
    c["geometry"]["pad_ltrb"] = [0, 1, 0, 0]
    assert pair.check(2)[0]["errors"] == ["GEOMETRY_INVALID"]
    c["geometry"].update(pad_ltrb=[0] * 4, evidence="derived")
    assert pair.check(2)[0]["errors"] == ["MISSING"]
    del c["geometry"], c["stages"]["letterbox"]
    d = pair.check(2)[0]
    assert [x["status"] for x in d["stages"].values()] == [
        "PASS",
        "SKIP",
        "INCOMPLETE",
        "PASS",
    ]
    del c["stages"]["decoded"]
    pair.check(2)
    pair.policy["mode"] = "input"
    assert pair.check(0)[0]["first_diff"] is None


@pytest.mark.parametrize(
    "change",
    [
        "policy",
        "reference",
        "coverage",
        "old_incomplete",
        "run_id",
        "entry",
        "engine",
        "status",
        "support",
        "counts",
        "exit",
        "geometry",
        "mode",
        "omitted",
        "producer",
        "suite",
    ],
)
def test_b22_baseline(pair, change):
    if change == "old_incomplete":
        del pair.item()["stages"]["model_input"]
    pair.check(2 if change == "old_incomplete" else 0)
    old = pair.out / "report.json"
    report = load(old)
    if change != "run_id":
        pair.runs["c"]["run_id"] = "new"
    if change == "reference":
        pair.runs["r"]["run_id"] = "reference"
    if change == "policy":
        pair.policy["atol"] = 1e-5
    if change == "suite":
        pair.suite["suite_id"] = "changed"
    if change == "coverage":
        del pair.item()["stages"]["resized"]
    if change == "entry":
        pair.runs["c"]["producer"]["entry"] = "other"
    if change == "producer":
        pair.runs["c"]["producer"]["name"] = "other"
    if change == "engine":
        report["engine_version"] = "other"
    if change == "status":
        report["cases"][0]["status"] = "DIFF"
    if change == "support":
        report["cases"][0]["stages"]["decoded"]["codes"] = ["VALUE"]
    if change == "counts":
        report["cases"][0]["stages"]["decoded"]["metrics"]["different_elements"] = 2
    if change == "exit":
        report["exit_code"] = 2
    if change == "geometry":
        report["cases"][0]["cand_geometry"]["resized_wh"] = [4, 4]
    if change == "mode":
        report["mode"] = "input"
    if change == "omitted":
        del report["cases"][0]["first_diff"]
    write(old, report)
    assert b"BASELINE_CHANGED" in pair.check(2, old=old, invalid=True)


def test_b23_b26_all_transitions(tmp_path):
    p = Pair(tmp_path, ("a", "b", "c", "d", "e"))
    for i in [0, 2]:
        p.put("c", "model_input", p.tensor(1), i)
    p.check(1)
    old = p.out / "report.json"
    p.runs["c"].update(run_id="fresh")
    p.runs["c"]["producer"]["settings"] = ["auto=false", "center=false", "pad=114"]
    p.put("c", "model_input", p.tensor(), 0)
    p.put("c", "model_input", p.tensor(1), 1)
    p.check(1, old=old)
    assert [item["change"] for item in p.changes["cases"]] == [
        "resolved",
        "new",
        "persistent",
        "unchanged",
        "unchanged",
    ]
    del p.item(index=4)["stages"]["model_input"]
    p.check(2, old=old)
    assert p.changes["cases"][4]["change"] == "unverified"
    assert p.changes["environment_changes"] == [
        "auto=∅ -> false",
        "center=true -> false",
    ]


@pytest.mark.parametrize(
    "kind",
    [
        "jpg",
        "gray",
        "rgba",
        "exif",
        "anim",
        "link",
        "broken",
        "empty",
        "transparent",
        "tail",
    ],
)
def test_b27_png_only(tmp_path, kind):
    d = tmp_path / "in"
    d.mkdir()
    im = Image.new("RGB", (41, 28), (152, 10, 78))
    p = d / "hidden.png"
    im.save(d / "good.png")
    if kind == "jpg":
        im.save(p, "JPEG")
    if kind == "gray":
        im.convert("L").save(p)
    if kind == "rgba":
        im.convert("RGBA").save(p)
    if kind == "transparent":
        im.save(p, transparency=(152, 10, 78))
    if kind == "exif":
        exif = Image.Exif()
        exif[274] = 6
        im.save(p, exif=exif)
    if kind == "anim":
        im.save(p, save_all=True, append_images=[Image.new("RGB", im.size)])
    if kind == "link":
        p.symlink_to(d / "good.png")
    if kind == "broken":
        p.write_bytes((d / "good.png").read_bytes()[:-10])
    if kind == "empty":
        (d / "good.png").unlink()
    if kind == "tail":
        p.write_bytes((d / "good.png").read_bytes() + b"tail")
    invoke(2, "init", "--images", d, "--out", tmp_path / "set")
    assert not (tmp_path / "set").exists()


def test_b28_b29_deterministic_atomic(pair):
    pair.check(0, env=dict(os.environ, RAYON_NUM_THREADS="4"))
    prev = pair.out
    before = (prev / "report.json").read_bytes()
    pair.check(0, env=dict(os.environ, RAYON_NUM_THREADS="1"))
    assert before == (pair.out / "report.json").read_bytes()
    pair.check(2, out=prev, invalid=True)
    pair.check(2, out=pair.root / "c" / "results", invalid=True)
    assert before == (prev / "report.json").read_bytes()
    assert not (pair.root / "c/results").exists()
    assert not list(pair.root.glob(".pixelaudit-*"))
    stub = pair.root / "unwritable"
    stub.mkdir()
    stub.chmod(0o555)
    try:
        if os.geteuid() != 0:
            pair.check(2, out=stub / "o", invalid=True)
    finally:
        stub.chmod(0o755)


def test_b30_case_limits(tmp_path):
    p = Pair(tmp_path, tuple(f"i{x}" for x in range(1000)), (1, 1))
    assert len(p.check(0)) == 1000

    # Reuse the tiny arrays and exercise the compressed, mixed report at
    # the case limit. Positional pairing would attach the wrong case IDs.
    for i in (0, 17, 999):
        del p.item("c", i)["stages"]["decoded"]
    for i in (17, 23, 500, 999):
        p.put("c", "model_input", p.tensor(0.25), index=i)
    p.put("c", "resized", p.image(1), index=11)
    p.runs["c"]["cases"].reverse()
    cases = p.check(2, html=True)
    analysis = load(p.out / "analysis.json")
    assert [c["id"] for c in cases] == list(analysis["cases"]) == sorted(p.ids)
    assert {c["id"] for c in cases if c["final_input"] == "DIFF"} == {"i17", "i23", "i500", "i999"}
    assert analysis["summary"] == dict(
        total=1000, passed=994, incomplete=3, confirmed_diff=5, input_diff=4, incomplete_with_diff=2
    )
    html = (p.out / "index.html").read_bytes()
    (view,) = json.loads(
        html.split(b'id="payload" type="application/json">')[1].split(b"</script>")[0]
    )
    raw = zlib.decompress(base64.b64decode(view["raw_zlib"]))
    assert raw == (p.out / "report.json").read_bytes()
    assert sha(raw) == analysis["report_sha256"]

    p.suite["cases"].append(dict(p.suite["cases"][0], id="x"))
    assert b"LIMIT" in p.check(2, invalid=True)


def test_init_privacy(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    for name in ("custA", "custB"):
        shutil.copy(GOLD / "bands-719.png", images / f"{name}.png")
    for n in (1, 2):
        out = tmp_path / str(n)
        invoke(0, "init", "--images", images, "-o", out)
        s = load(out / "suite.json")
        validate("suite", s)
        assert len({c["id"] for c in s["cases"]}) == 2 and "cust" not in str(s)
    assert (tmp_path / "1/suite.json").read_bytes() == (tmp_path / "2/suite.json").read_bytes()


@pytest.mark.parametrize(
    "where", ["policy", "sample", "producer", "trace", "geometry", "file", "enum"]
)
def test_reject_serde_positional_structs(pair, where):
    pair.prepare()
    if where == "policy":
        write(
            pair.root / "policy.json",
            [pair.policy[k] for k in ("schema", "policy_id", "mode", "target_wh", "atol", "rtol")],
        )
    elif where == "sample":
        pair.suite["cases"][0] = list(pair.suite["cases"][0].values())
        pair.prepare()
    else:
        run = pair.runs["c"]
        c = pair.item()
        if where == "producer":
            run["producer"] = [
                run["producer"][k]
                for k in (
                    "name",
                    "version",
                    "kind",
                    "platform",
                    "entry",
                    "model_family",
                    "libraries",
                    "settings",
                )
            ]
        if where == "trace":
            run["cases"][0] = [c[k] for k in ["id", "source_sha256", "stages", "geometry"]]
        if where == "geometry":
            c["geometry"] = list(c["geometry"].values())
        if where == "file":
            c["stages"]["model_input"] = list(c["stages"]["model_input"].values())
        if where == "enum":
            c["stages"]["model_input"]["layout"] = {"NCHW": None}
        pair.prepare()
    assert b"SCHEMA" in pair.check(2, invalid=True, prepare=False)


def test_explicit_preview_limits_to_one_id(tmp_path):
    import zlib
    from base64 import b64decode

    p = Pair(tmp_path, ("a", "z"))
    p.put("c", "model_input", p.tensor(0.25), 1)
    p.check(1)
    before = (p.out / "report.json").read_bytes()
    args = [
        "compare",
        "--suite",
        "suite.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "--policy",
        "policy.json",
        "--preview",
        "local",
        "--preview-case",
    ]
    invoke(2, *args, "absent", "-o", "no", cwd=tmp_path)
    assert not (tmp_path / "no").exists()
    invoke(1, *args, "z", "-o", "view", cwd=tmp_path)
    assert (tmp_path / "view/report.json").read_bytes() == before
    text = (tmp_path / "view/index.html").read_text()
    view = json.loads(
        text.split('<script id="payload" type="application/json">')[1].split("</script>")[0]
    )[0]
    assert all(k.startswith("z/") for k, v in view["preview"]["items"].items() if "pixels" in v)
    x = view["preview"]["items"]["z/model_input"]["pixels"]
    assert zlib.decompress(b64decode(x["data"])) == p.tensor().tobytes() + p.tensor(0.25).tobytes()


@pytest.mark.parametrize(
    "bad",
    [
        "json_budget",
        "array_budget",
        "total_budget",
        "stage_path",
        "null",
        "version",
        "control",
        "empty_setting",
        "duplicate_setting",
        "html_name",
        "pad_geometry",
    ],
)
def test_preflight_limits_and_declarations(pair, bad):
    import copy

    pair.prepare()
    run = pair.runs["c"]
    if bad == "json_budget":
        path = pair.root / "c/run.json"
        with path.open("ab") as f:
            f.truncate(8 * 1024 * 1024 + 1)
    if bad == "array_budget":
        with (pair.root / "c/data/model_input-None.npy").open("ab") as f:
            f.truncate(256 * 1024 * 1024 + 1)
        assert pair.check(2)[0]["errors"] == ["LIMIT"]
        return
    if bad == "total_budget":
        pair.item()["stages"]["model_input"]["shape"] = [1, 3, 4096, 4096]
        run["cases"] = [dict(copy.deepcopy(pair.item()), id=f"q{i}") for i in range(100)]
    if bad == "null":
        pair.item()["geometry"] = None
    if bad == "version":
        run["schema"] = 2
    if bad == "stage_path":
        pair.item()["stages"]["decoded"]["file"] = "data/nested/test.npy"
    if bad == "control":
        run["producer"]["entry"] = "torch\nsecret"
    if bad == "empty_setting":
        run["producer"]["settings"] = []
    if bad == "duplicate_setting":
        run["producer"]["settings"] = ["rect=false", "rect=true"]
    if bad == "html_name":
        run["producer"]["model_family"] = '</script>"<img src=x onerror="x">'
    if bad == "pad_geometry":
        pair.item()["geometry"]["pad_ltrb"] = [0, 0, 0, 8193]
    if bad == "stage_path":
        assert pair.check(2)[0]["errors"] == ["UNSAFE_PATH"]
        return
    msg = pair.check(2, invalid=True, prepare=bad != "json_budget")
    assert (b"LIMIT" if "budget" in bad else b"SCHEMA") in msg


def test_b29_output_race(tmp_path):
    p = Pair(tmp_path)
    p.prepare()
    cmd = [
        BIN,
        "compare",
        "--suite",
        "suite.json",
        "--policy",
        "policy.json",
        "--ref",
        "r",
        "--cand",
        "c",
        "-o",
        "same",
        "--no-html",
    ]
    jobs = [
        subprocess.Popen(cmd, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(8)
    ]
    for j in jobs:
        j.communicate(timeout=8)
    assert sorted(j.returncode for j in jobs) == [0] + [2] * 7
    assert load(tmp_path / "same/report.json")["status"] == "PASS"
    assert not list(tmp_path.glob(".pixelaudit-*"))


def test_report_discloses_only_mismatching_source_prefixes(pair):
    import re

    def payload():
        text = (pair.out / "index.html").read_text()
        script = re.search(r'<script id="payload" type="application/json">(.*?)</script>', text)
        return json.loads(script[1])[0]["preview"]["context"]["s-41"]

    pair.check(0, html=True)
    assert "source_prefixes" not in payload()
    pair.item()["source_sha256"] = sha(b"other")
    pair.check(2, html=True)
    context = payload()
    assert context["source_prefixes"] == [sha(b"shared")[:12]] * 2 + [sha(b"other")[:12]]
    assert (
        context["declared"]["model_input"]
        == [{"dtype": "<f4", "layout": "NCHW", "channels": "RGB"}] * 2
    )
    text = (pair.out / "index.html").read_text()
    assert sha(b"other") not in text and sha(b"shared") not in text
    assert "data/decoded-None.npy" not in text and str(pair.root) not in text


@pytest.mark.parametrize("same", [True, False])
def test_ref_and_candidate_are_independent_records(pair, same):
    if same:
        pair.runs["c"] = pair.runs["r"]
    else:
        pair.runs["c"]["run_id"] = "r"
    assert b"CASE_SET" in pair.check(2, invalid=True)


def test_recheck_rejects_impossible_old_identity(pair):
    pair.check(0)
    previous = pair.out / "report.json"
    old = load(previous)
    old["cand_id"] = old["ref_id"]
    write(previous, old)
    pair.runs["c"]["run_id"] = "recheck"
    assert b"BASELINE_CHANGED" in pair.check(2, old=previous, invalid=True)


def test_b29_interrupted_demo_does_not_publish(pair):
    from time import monotonic

    pair.check(0)
    before = (pair.out / "report.json").read_bytes()
    dest = pair.root / "inflight"
    with subprocess.Popen(
        [BIN, "demo", "--preview", "local", "-o", dest], cwd=pair.root, stderr=subprocess.PIPE
    ) as child:
        try:
            end = monotonic() + 10
            while child.poll() is None and monotonic() < end:
                if next(pair.root.glob(".pixelaudit-*/evidence/*/data/*.npy"), None):
                    child.kill()
                    break
            assert child.wait(timeout=10) < 0
        finally:
            if child.poll() is None:
                child.kill()
    assert not dest.exists()
    assert before == (pair.out / "report.json").read_bytes()
    assert not list(pair.root.glob(".pixelaudit-*/index.html"))
