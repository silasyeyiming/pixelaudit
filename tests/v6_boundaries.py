"""Public synthetic inputs and independent, literal V6 boundary oracles.

The single image is a generated 12 x 7 RGB PNG. Every source pixel is (16, 16, 16).
No product code, CLI output, private study, or archived fixture supplies a truth value.
"""

import struct
import zlib
from copy import deepcopy

import numpy as np
from test_protocol import Pair, sha

INPUT = "model_input"
STAGES = ("decoded", "resized", "letterbox", INPUT)
FILES = ("--suite", "suite.json", "--policy", "policy.json", "--ref", "r", "--cand", "c")
ATOL = 2**-20
KNOWN = struct.unpack("<f", struct.pack("<f", 16 / 255))[0]
PEAK = 0.625 - KNOWN


def numeric(relation, nonzero, over, pixels, maximum, location=None, first=None):
    return dict(
        relation=relation,
        nonzero_elements=nonzero,
        over_tolerance_elements=over,
        over_tolerance_pixels=pixels,
        max_abs=maximum,
        max_at_xyc=location,
        first_over_xyc=first,
    )


EQUAL = numeric("EQUAL", 0, 0, 0, 0)
UNAVAILABLE = numeric("UNAVAILABLE", None, None, None, None)
DECODE_DELTA = numeric("OVER_TOLERANCE", 1, 1, 1, 1, [0, 0, 0], [0, 0, 0])
INPUT_DELTA = numeric("OVER_TOLERANCE", 1, 1, 1, PEAK, [10, 0, 1], [10, 0, 1])
EXACT_BOUNDARY = numeric("WITHIN_TOLERANCE", 1, 0, 0, ATOL, [10, 0, 1])
TIED = numeric("OVER_TOLERANCE", 4, 4, 3, PEAK, [0, 1, 2], [2, 0, 2])


def expected(status, final, model, *, first_numeric=None, first_contract=None, **other):
    return dict(
        status=status,
        final_input=final,
        model_input=model,
        first_numeric=first_numeric,
        first_contract=first_contract,
        **other,
    )


# R2's known answer is external to the pairwise comparison. Neither side is correct.
# The flat NCHW offset 94 is channel 1, row 0, column 10 with 84 elements per plane.
CASES = {
    "R1": expected(
        "DIFF",
        "DIFF",
        EQUAL,
        first_contract=INPUT,
        raw_diff="PASS",
        ref_codes=["RANGE"],
        cand_codes=["RANGE"],
    ),
    "R2": expected("PASS", "PASS", EQUAL, wrong_vs_known={"ref": 252, "cand": 252}),
    "R3": expected("PASS", "PASS", EQUAL, skipped_resized=1),
    "R3_required": expected("INCOMPLETE", "PASS", EQUAL, missing="ref"),
    "R4": expected("DIFF", "PASS", EQUAL, first_numeric="decoded", decoded=DECODE_DELTA),
    "R5": expected("DIFF", "DIFF", INPUT_DELTA, first_numeric="decoded", decoded=DECODE_DELTA),
    "R6": expected("DIFF", "DIFF", INPUT_DELTA, first_numeric=INPUT),
    "N1_pass": expected("PASS", "PASS", EQUAL, wrong_vs_known={"ref": 0, "cand": 0}),
    "N2_overlap": expected("INCOMPLETE", "DIFF", INPUT_DELTA, first_numeric=INPUT, missing="cand"),
    "N3_source": expected(
        "INCOMPLETE",
        "INCOMPLETE",
        UNAVAILABLE,
        gap="SOURCE_MISMATCH",
        cand_codes=["SOURCE_MISMATCH"],
    ),
    "N4_nonfinite": expected(
        "DIFF", "DIFF", UNAVAILABLE, first_contract=INPUT, cand_codes=["NONFINITE"]
    ),
    "N5_shape": expected("DIFF", "DIFF", UNAVAILABLE, first_contract=INPUT, cand_codes=["SHAPE"]),
    "N6_threshold": expected("PASS", "PASS", EXACT_BOUNDARY),
    "N7_tie": expected("DIFF", "DIFF", TIED, first_numeric=INPUT),
}

CHANNEL = {
    "R7_exact": {"green": 128, "status": "DIFF", "orders": [[2, 1, 0]], "residual": 0},
    "R7_perturbed": {"green": 127, "status": "DIFF", "orders": [], "residual": 1},
}
ARCHIVE = {
    "N8_without_previous": {"status": "DIFF", "history": "UNVERIFIED"},
    "N8_missing_member": {"status": "ERROR", "exit_code": 2},
    "N9_modified_member": {"status": "ERROR", "exit_code": 2},
}

# All six remain failing at sample level. Each tuple gives a side, a code and its change.
# H1 keeps the reference fixed. H4 deliberately withholds the previous declarations.
HISTORY = {
    "H1_sides": [("ref", "ABI", "PERSISTENT"), ("cand", "ABI", "NO_LONGER_OBSERVED")],
    # The candidate loses a row, both missing the target and diverging
    # from the reference shape. Both identities must survive deduplication.
    "H2_codes": [
        ("cand", "ABI", "NO_LONGER_OBSERVED"),
        ("cand", "SHAPE", "NEW"),
        ("pair", "SHAPE", "NEW"),
    ],
    "H3_coordinates": [("pair", "VALUE", "PERSISTENT")],
    "H4_report": [("cand", "ABI", "PERSISTENT")],
    "R6": [("cand", "ABI", "NO_LONGER_OBSERVED"), ("pair", "VALUE", "NEW")],
    "H6_new_id": [("pair", "VALUE", "PERSISTENT")],
}


def original():
    """Encode constant RGB scanlines with PNG filter 0 and no ancillary chunks."""

    def chunk(tag, payload):
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", 12, 7, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + bytes([16]) * 36) * 7))
        + chunk(b"IEND", b"")
    )


def fixture(root, names):
    """Build independent batches with a common fixed reference and a separate old run."""
    assert names and all(name in CASES or name in HISTORY for name in names)
    ids = [f"item-{n:04d}" for n in range(1, len(names) + 1)]
    p = Pair(root, ids, size=(12, 7))
    p.suite.update(kind="synthetic", suite_id="boundary")
    p.policy.update(atol=ATOL, policy_id="inclusive")
    (root / "originals").mkdir()
    (root / "prior/data").mkdir(parents=True)
    p.runs["prior"] = deepcopy(p.runs["c"])
    p.runs["prior"]["run_id"] = "prior"
    for run in p.runs.values():
        run["producer"].update(
            kind="synthetic",
            entry="fixture",
            model_family="fixture-no-model",
            libraries=["numpy"],
            platform="offline",
        )
    source = original()
    for i, name in enumerate(names):
        (root / "originals" / (ids[i] + ".png")).write_bytes(source)
        p.suite["cases"][i]["source_sha256"] = sha(source)
        for side in ("r", "c", "prior"):
            candidate, old = side == "c", side == "prior"
            case = p.item(side, i)
            case["geometry"]["evidence"] = "synthetic"
            case["source_sha256"] = (
                sha(b"other") if candidate and name == "N3_source" else sha(source)
            )
            case["stages"].clear()
            for stage in STAGES[:-1]:
                if side == "r" and (
                    (name, stage) in {("R3", "resized"), ("R3_required", "decoded")}
                ):
                    continue
                if candidate and name == "N2_overlap" and stage == "decoded":
                    continue
                image = p.image(16)
                if candidate and name in ("R4", "R5") and stage == "decoded":
                    image[0, 0, 0] = 17
                p.put(side, stage, image, index=i)
            tensor = p.tensor({"R1": -0.5, "R2": 0}.get(name, 16 / 255))
            channels = "RGB"
            if name == "H1_sides" and not candidate:
                channels = "BGR"
            if old and name in ("R6", "H2_codes"):
                channels = "BGR"
            if name == "H4_report":
                if old:
                    tensor = tensor.astype("|u1")
                if candidate:
                    channels = "BGR"
            if old and name == "H3_coordinates":
                tensor[0, 2, 4, 8] = 0.5
            if name == "H6_new_id" and old:
                tensor.flat[94] = 0.625
            if candidate:
                if name in ("R5", "R6", "N2_overlap", "H3_coordinates", "H6_new_id"):
                    tensor.flat[94] = 0.625
                if name == "N4_nonfinite":
                    tensor.flat[94] = np.nan
                if name in ("N5_shape", "H2_codes"):
                    tensor = tensor[:, :, :-1, :].copy()
                if name == "N6_threshold":
                    tensor.flat[94] = KNOWN + ATOL
                if name == "N7_tie":
                    tensor[0, 2, 0, 2] = 0.125
                    tensor[0, 1, 1, 0] = 0.25
                    tensor[0, 2, 1, 0] = 0.625
                    tensor[0, 0, 1, 1] = 0.625
            p.put(side, INPUT, tensor, index=i, channels=channels)
    p.prepare()
    return p


def channel_arrays(root, green):
    a = np.empty((640, 640, 3), dtype="|u1")
    a[:] = [0, 128, 255]
    b = a[:, :, ::-1].copy()
    b[0, 0, 1] = green
    np.save(root / "a.npy", a, allow_pickle=False)
    np.save(root / "b.npy", b, allow_pickle=False)
    return int(np.count_nonzero(a != b[:, :, ::-1]))


def known_answer(pair, index=0):
    counts = {}
    for side, key in [("r", "ref"), ("c", "cand")]:
        path = pair.root / side / pair.item(side, index)["stages"][INPUT]["file"]
        a = np.load(path, allow_pickle=False)
        counts[key] = sum(float(v) != KNOWN for v in a.flat)
    return counts
