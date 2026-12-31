"""Exercise native packaging checks without pretending to run a foreign executable."""

import importlib
import shutil

import pytest
from test_protocol import ROOT


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    return [
        importlib.import_module(f"scripts.{n}")
        for n in ("public_inputs", "public_package", "verify_linux")
    ]


def test_reviewed_inputs(modules, tmp_path):
    inputs, _, _ = modules
    data = inputs.inputs(ROOT)
    assert all(str(f.relative_to(ROOT)) in data for f in (ROOT / "web").rglob("*") if f.is_file())
    for file in data:
        dest = tmp_path / file
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / file, dest)
    assert inputs.inputs(tmp_path) == data
    extra = tmp_path / "web/nested"
    extra.mkdir()
    (extra / "reader.js").write_text("/* newly embedded */")
    assert inputs.inputs(tmp_path) != data
    (tmp_path / "src/main.rs").write_text('const V: &str = include_str!("../notes.txt");')
    with pytest.raises(ValueError):
        inputs.inputs(tmp_path)


def test_native_identity_guard(modules):
    _, pkg, verify = modules
    assert set(verify.HOSTS) == {v[0] for v in pkg.GNU.values()}
    for target, (arch, machine) in pkg.GNU.items():
        assert pkg.name_of("1.2.3", target) == f"pixelaudit-1.2.3-linux-{arch}-gnu"
        header = bytearray(64)
        header[:6] = b"\x7fELF\x02\x01"
        header[16:20] = bytes([3, 0, machine, 0])
        data = bytes(header) + b"PixelAudit CLI 1.2.3\n"
        pkg.check_cli(target, data, "1.2.3")
        for corrupt in (data[1:], data[:18] + b"\0\0" + data[20:], data + data):
            with pytest.raises(ValueError):
                pkg.check_cli(target, corrupt, "1.2.3")
        with pytest.raises(ValueError):
            pkg.check_cli(target, data, "1.2.4")


@pytest.fixture
def packet(modules, tmp_path, monkeypatch):
    """A structural fixture only. It is never executed or uploaded."""
    import tomllib

    inputs, pkg, _ = modules
    lock = tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
    root = next(d for d in lock if d["name"] == "pixelaudit")
    direct = {n.split()[0] for n in root["dependencies"]}
    # Include an indirect dependency so removing it exercises host verification.
    chosen = [d for d in lock if d["name"] in direct | {"adler2"}]
    notes = {}
    records = []
    for d in chosen:
        file = f"notices/{d['name']}-{d['version']}/LICENSE"
        notes[file] = (b"fixture notice", 0o644)
        records.append(
            dict(
                crate=d["name"],
                version=d["version"],
                crate_sha256=d["checksum"],
                license="fixture",
                notices=[file],
            )
        )
    for name in ("COPYRIGHT-library.html", "MIT.txt", "Apache-2.0.txt"):
        notes["notices/rust/" + name] = (b"fixture text", 0o644)
    notes["notices/packages.json"] = (pkg.encode(records), 0o644)
    monkeypatch.setattr(pkg, "notices", lambda *a, **kw: notes)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    version = root["version"]
    name = pkg.name_of(version, pkg.NATIVE)
    marker = b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01" + b"\0" * 4 + b"\x02\0\0\0"
    binary = marker + f"PixelAudit CLI {version}\n".encode()
    path = tmp_path / "header-only"
    path.write_bytes(binary)
    receipt = inputs.receipt(ROOT, pkg.NATIVE, path)
    files = pkg.minimal(ROOT, pkg.NATIVE, binary, receipt)
    return name, files, records


def pack(tmp_path, pkg, name, files):
    target = tmp_path / f"{name}.tar.gz"
    target.write_bytes(pkg.compressed(name, pkg.with_checksums(files)))
    return target


def test_host_and_offline_verifier_pin_same_archive(packet, modules, tmp_path):
    _, pkg, offline = modules
    name, data, _ = packet
    archive = pack(tmp_path, pkg, name, data)
    receipt = pkg.verify(archive, pkg.NATIVE)
    assert receipt["sha256"] == offline.sha(archive)
    offline.verify_pin(archive, receipt["sha256"])
    for missing in ("", None, "0" * 64):
        with pytest.raises(ValueError):
            offline.verify_pin(archive, missing)
    with archive.open("ab") as f:
        f.write(b"extra payload")
    with pytest.raises(ValueError):
        pkg.verify(archive, pkg.NATIVE)
    with pytest.raises(ValueError):
        offline.verify_pin(archive, receipt["sha256"])


@pytest.mark.parametrize(
    "change",
    [
        "unlisted",
        "empty",
        "wrong-license",
        "missing-crate",
        "wrong-version",
        "invalid-guide",
        "foreign-notice",
        "repeated-path",
        "stale-binary",
        "mismatched-digest",
        "missing-rust",
        "empty-license-field",
    ],
)
def test_rehashing_the_archive_cannot_repair_a_broken_manifest(packet, modules, tmp_path, change):
    _, pkg, offline = modules
    name, data, deps = packet
    row = next(x for x in deps if x["crate"] == "serde")
    (notice,) = row["notices"]
    if change == "unlisted":
        data["notices/local-only.txt"] = (b"extra information", 0o644)
    if change == "empty":
        data[notice] = (b"  \n", 0o644)
    if change == "wrong-license":
        data["LICENSE"] = (b"wrong", 0o644)
    if change == "missing-crate":
        deps.remove(row)
        del data[notice]
    if change == "wrong-version":
        row["version"] += ".0"
    if change == "invalid-guide":
        data["START.md"] = (b"incomplete guide", 0o644)
    if change == "foreign-notice":
        row["notices"] = ["notices/rust/MIT.txt"]
    if change == "repeated-path":
        row["notices"].append(notice)
    if change == "stale-binary":
        data["pixelaudit"] = (data["pixelaudit"][0] + b"changed", 0o755)
    if change == "mismatched-digest":
        row["crate_sha256"] = "a" * 64
    if change == "missing-rust":
        del data["notices/rust/MIT.txt"]
    if change == "empty-license-field":
        row["license"] = " "
    data["notices/packages.json"] = (pkg.encode(deps), 0o644)
    archive = pack(tmp_path, pkg, name, data)
    with pytest.raises(ValueError):
        offline.unpack(archive, tmp_path / "extract", name)


@pytest.mark.parametrize("change", ["crate", "guide", "notice", "rust", "compiler"])
def test_host_reconstructs_exact_guide_and_notices(packet, modules, tmp_path, change):
    import json

    _, pkg, _ = modules
    name, data, _ = packet
    deps = json.loads(data["notices/packages.json"][0])
    row = next(x for x in deps if x["crate"] == "adler2")
    (notice,) = row["notices"]
    if change == "crate":
        deps.remove(row)
        del data[notice]
        data["notices/packages.json"] = (pkg.encode(deps), 0o644)
    if change == "compiler":
        proof = json.loads(data["build.json"][0])
        proof["cargo"] += "-other"
        data["build.json"] = (pkg.encode(proof), 0o644)
    if change in ("guide", "notice", "rust"):
        key = dict(guide="START.md", notice=notice, rust="notices/rust/MIT.txt")[change]
        data[key] = (data[key][0] + b"unreviewed addition", 0o644)
    archive = pack(tmp_path, pkg, name, data)
    with pytest.raises(ValueError):
        pkg.verify(archive, pkg.NATIVE)
