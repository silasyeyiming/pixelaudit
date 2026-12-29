import hashlib
import json
import struct
import zlib


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return sha(path.read_bytes())


def save(path, value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    path.write_text(data, encoding="utf-8")
    return sha(data.encode())


def load(path):
    return json.loads(path.read_bytes())


def inventory(root):
    return {
        p.relative_to(root).as_posix(): [digest(p), p.stat().st_mode & 0o777]
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def fixture(folder, *, state="diff"):
    """Tiny known control, independent of a model, network and repository."""
    check(state in {"diff", "fixed", "gap"}, "unknown fixture")
    originals = folder / "originals"
    originals.mkdir(parents=True)

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    image = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(26)))
        + chunk(b"IEND", b"")
    )
    rows = []
    for key in ("case-A", "case-B"):
        (originals / f"{key}.png").write_bytes(image)
        rows.append(dict(id=key, source_sha256=sha(image), wh=[4, 2]))
    suite = save(
        folder / "suite.json", dict(schema=1, suite_id="tiny", kind="captured", cases=rows)
    )
    save(
        folder / "policy.json",
        dict(schema=1, policy_id="strict", mode="full", target_wh=[4, 2], atol=1e-6, rtol=0),
    )

    def array(path, model, diff):
        fmt, shape = ("<f4", (1, 3, 2, 4)) if model else ("|u1", (2, 4, 3))
        header = f"{{'descr': '{fmt}', 'fortran_order': False, 'shape': {shape}, }}".encode()
        header = header.ljust(117) + b"\n"
        payload = struct.pack("<24f", 0.5 if diff else 0, *([0] * 23)) if model else bytes(24)
        npy = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + payload
        path.write_bytes(npy)
        return dict(
            file=f"data/{path.name}",
            sha256=sha(npy),
            shape=shape,
            dtype=fmt,
            layout="NCHW" if model else "HWC",
            channels="RGB" if model else "BGR",
        )

    for role in ("reference", "candidate"):
        base = folder / role
        (base / "data").mkdir(parents=True)
        cases = []
        for i, row in enumerate(rows, 1):
            stages = {}
            for stage in ("decoded", "resized", "letterbox", "model_input"):
                if state == "gap" and role == "candidate" and i == 1 and stage == "decoded":
                    continue
                diff = role == "candidate" and state != "fixed" and i == 2
                stages[stage] = array(
                    base / "data" / f"{stage}-{i}.npy", stage == "model_input", diff
                )
            cases.append(
                dict(
                    id=row["id"],
                    source_sha256=row["source_sha256"],
                    stages=stages,
                    geometry=dict(resized_wh=[4, 2], pad_ltrb=[0] * 4, evidence="observed"),
                )
            )
        producer = dict(
            name=role,
            version="1",
            kind="captured",
            platform="cpu",
            entry="predict",
            model_family="example",
            libraries=["test=1"],
            settings=["channels=RGB"],
        )
        run_id = role if role == "reference" else f"{role}-{state}"
        save(
            base / "run.json",
            dict(
                schema=1,
                run_id=run_id,
                suite_sha256=suite,
                producer=producer,
                cases=cases[::-1] if role == "candidate" else cases,
            ),
        )
    return folder
