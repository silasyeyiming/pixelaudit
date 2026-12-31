"""Sample windows preserve measurement order and never override missing evidence."""

import json
import subprocess

import pytest
from test_protocol import BIN, Pair, invoke, load

ARGS = [
    "compare",
    "--suite",
    "suite.json",
    "--policy",
    "policy.json",
    "--ref",
    "r",
    "--cand",
    "c",
    "--explain",
]


def inputs(folder):
    p = Pair(folder, ids=[f"slot-{i:02d}" for i in reversed(range(11))], size=(23, 17))
    x = p.tensor()
    x[0, 2, 8, 9] = x[0, 0, 8, 1] = 0.5
    x[0, 1, -1, -1] = 0.25
    p.put("c", "model_input", x, index=0)
    p.item("r", 1)["stages"].pop("model_input")
    p.put("c", "letterbox", p.image(129), index=5).write_bytes(b"broken")
    p.item("c", 7)["stages"].pop("resized")
    p.prepare()


def test_parallel_replay(tmp_path):
    inputs(tmp_path)
    outputs = []
    for n in (None, 1, 2, 4, 4):
        i = len(outputs)
        opts = ["--workers", str(n)] if n else []
        if i == 4:
            opts.extend(["--memory-mib", "24"])
        out = tmp_path / f"compare{i}"
        p = invoke(2, *ARGS, *opts, "--preview", "local", "-o", out, cwd=tmp_path)
        report = load(out / "report.json")
        assert report["status"] == "INCOMPLETE"
        assert report["cases"][-1]["stages"]["model_input"]["metrics"]["max_at_xyc"] == [1, 8, 0]
        invoke(2, "inspect", out, "--json=2", "--all")
        outputs.append({f.name: f.read_bytes() for f in out.iterdir() if f.is_file()})
        assert outputs[-1] == outputs[0]
        assert not p.stdout
    for n in (1, 2, 4):
        p = invoke(2, *ARGS, "--workers", str(n), "--json=2", "-o", f"check{n}", cwd=tmp_path)
        assert not p.stderr and json.loads(p.stdout)["status"] == "INCOMPLETE"
        if n == 1:
            first = p.stdout
        assert p.stdout == first


@pytest.mark.parametrize(
    "flags", [["--workers", "0"], ["--workers", "65"], ["--workers", "4", "--memory-mib", "1"]]
)
def test_budget_rejection_is_atomic(tmp_path, flags):
    inputs(tmp_path)
    r = invoke(2, *ARGS, *flags, "-o", "blocked", "--json=2", cwd=tmp_path)
    assert not (tmp_path / "blocked").exists()
    assert json.loads(r.stdout)["operation_status"] == "ERROR"


def test_interruption_does_not_publish(tmp_path):
    inputs(tmp_path)
    proc = subprocess.Popen(
        [BIN, *ARGS, "--workers", "2", "-o", "cancelled"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    proc.terminate()
    assert proc.wait(timeout=10) != 0 and not (tmp_path / "cancelled").exists()


def test_multiple_read_errors_keep_serial_order(tmp_path):
    p = Pair(tmp_path, ids=[f"broken-{i:02d}" for i in range(12)])
    for index in range(12):
        for side in ("r", "c"):
            p.put(side, "model_input", p.tensor(index / 15), index=index).write_bytes(b"bad")
    p.prepare()
    for count in (1, 4, 2):
        proc = invoke(2, *ARGS, "--workers", str(count), "-o", f"r{count}", cwd=tmp_path)
        rows = [s for s in proc.stderr.splitlines() if b" / model_input / " in s]
        assert len(rows) == 24
        if count == 1:
            expected = rows
        assert rows == expected
