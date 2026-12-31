"""Exercise real long-lived producers, isolation and malformed streams."""

import os
import subprocess

import numpy as np
import pytest
from PIL import Image
from test_protocol import ROOT, invoke, load, validate


def prepare(root):
    d = root / "inputs"
    d.mkdir()
    for i in range(3):
        Image.fromarray((np.arange(60, dtype=np.uint8) + i).reshape(4, 5, 3)).save(
            d / f"sample {i}.png"
        )
    invoke(0, "init", "--images", d, "-o", root / "spec", "--width", "5", "--height", "4")


def capture(root, code, program, out, *flags):
    return invoke(
        code,
        "capture",
        "--suite",
        "spec/suite.json",
        "--images",
        "inputs",
        "--program",
        program,
        "-o",
        out,
        *flags,
        cwd=root,
    )


def test_real_pair(tmp_path):
    prepare(tmp_path)
    exe = tmp_path / "native producer"
    subprocess.run([ROOT / "examples/build.sh", exe], check=True, timeout=45)
    args = [
        "pair",
        "--images",
        "inputs",
        "--ref-program",
        ROOT / "examples/reference.py",
        "--cand-program",
        exe,
        "--width",
        "5",
        "--height",
        "4",
    ]
    for flags, name in [([], "serial"), (["--resident", "--workers", "2"], "reused")]:
        invoke(0, *args, *flags, "-o", name, cwd=tmp_path)
        audit = tmp_path / name / "report"
        invoke(0, "inspect", audit, "--all", "--json=2")
        validate("evidence-v2", load(audit / "evidence.json"))
        assert load(audit / "report.json")["status"] == "PASS"
        for side in ["ref", "cand"]:
            identity = load(tmp_path / name / side / "capture.json")["identity"]
            assert ("resident_check" in identity) == bool(flags)
            assert len(set(row["challenge"] for row in identity["cases"])) == 3
            if flags:
                assert (
                    identity["resident_check"]["model_input_sha256"]
                    == identity["cases"][0]["model_input_sha256"]
                )
                assert identity["resident_check"]["challenge"] not in {
                    row["challenge"] for row in identity["cases"]
                }
    for side in ["ref", "cand"]:
        one = load(tmp_path / "serial" / side / "run.json")
        two = load(tmp_path / "reused" / side / "run.json")
        assert one["cases"] == two["cases"] and one["run_id"] != two["run_id"]


def faulty(root, cause):
    file = root / "problem"
    file.write_text(f"""#!/usr/bin/env python3
import os,sys,time
from pathlib import Path
sys.path.insert(0,{str(ROOT / "adapters/python")!r})
import numpy as np
from pixelaudit_capture import Live
from PIL import Image
fail={cause!r}
Path('pid').write_text(str(os.getpid()))
if fail=='startup':time.sleep(15)
print("READY\\tpixelaudit.resident/1",flush=True)
for line in sys.stdin:
    action,num,case,nonce,digest,scope,path,out=line.rstrip('\\n').split('\\t')
    if fail=='crash' and num=='2':os._exit(3)
    if fail=='timeout' and num=='2':time.sleep(15)
    os.environ.update(PIXELAUDIT_CASE=case,PIXELAUDIT_CHALLENGE=nonce,PIXELAUDIT_INPUT=path,PIXELAUDIT_OUTPUT=out)
    data=np.array(Image.open(path)).transpose(2,0,1)[None].astype('<f4')/255
    if num=='1':
        prior=data.copy()
        oldnonce=nonce
    if fail=='state' and num!='1':data=prior+0.25
    if fail=='mixed' and num=='2':os.environ['PIXELAUDIT_CHALLENGE']=oldnonce
    if fail!='partial' or num!='2':Live().tensor(data)
    if fail=='order' and num=='2':num='1'
    if fail=='stale' and num=='2':nonce=oldnonce
    if fail=='digest' and num=='2':digest='0'*64
    if fail=='oversize':print('a'*8192)
    print('\\t'.join(['DONE',num,case,nonce,digest]),flush=True)
if fail=='trailing':print('stale',flush=True)
if fail=='exit':sys.exit(1)
""")
    file.chmod(0o755)
    return file


@pytest.mark.parametrize(
    "cause",
    [
        "startup",
        "crash",
        "timeout",
        "mixed",
        "order",
        "stale",
        "partial",
        "digest",
        "state",
        "oversize",
        "trailing",
        "exit",
    ],
)
def test_bad_stream_never_commits_and_restarts(tmp_path, cause):
    prepare(tmp_path)
    job = faulty(tmp_path, cause)
    p = capture(
        tmp_path,
        2,
        job,
        "not-complete",
        "--resident",
        "--timeout",
        "2" if cause in ("timeout", "startup") else "10",
    )
    assert not p.stdout and not (tmp_path / "not-complete").exists()
    assert not list(tmp_path.glob(".pixelaudit-*"))
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)
    if cause == "crash":
        capture(tmp_path, 0, ROOT / "examples/reference.py", "restarted", "--resident")
        assert len(load(tmp_path / "restarted/run.json")["cases"]) == 3


def test_requires_compatible_producer_and_does_not_inherit_mode(tmp_path, monkeypatch):
    prepare(tmp_path)
    exe = tmp_path / "incompatible"
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    capture(tmp_path, 2, exe, "no", "--resident")
    monkeypatch.setenv("PIXELAUDIT_RESIDENT", "1")
    capture(tmp_path, 0, ROOT / "examples/reference.py", "yes")
    assert "resident_check" not in load(tmp_path / "yes/capture.json")["identity"]


def test_cached_result_with_fresh_receipts_cannot_pass(tmp_path):
    # A common integration bug is caching OUTPUT by input shape. Rechecking
    # just the first case would see exactly what the producer had cached.
    prepare(tmp_path)
    program = tmp_path / "cache"
    program.write_text(f"""#!/usr/bin/env python3
import sys
sys.path.insert(0,{str(ROOT / "adapters/python")!r})
from pixelaudit_capture import Live
from pixelaudit_resident import serve
from PIL import Image
import numpy as np
cache = {{}}
def produce():
    job = Live()
    with Image.open(job.input) as image:
        x = np.asarray(image).transpose(2,0,1)[None].astype("<f4")/255
    job.tensor(cache.setdefault(x.shape, x))
serve(produce)
""")
    program.chmod(0o755)
    capture(tmp_path, 0, program, "fresh")
    assert (
        len(
            {
                r["model_input_sha256"]
                for r in load(tmp_path / "fresh/capture.json")["identity"]["cases"]
            }
        )
        == 3
    )
    capture(tmp_path, 2, program, "stale", "--resident")
    assert not (tmp_path / "stale").exists()


@pytest.mark.parametrize("status", [0, 9])
def test_descendants_reaped_after_shutdown(tmp_path, status):
    import time

    prepare(tmp_path)
    program = tmp_path / "descendant"
    program.write_text(f"""#!/usr/bin/env python3
import sys,subprocess
from pathlib import Path
sys.path.insert(0,{str(ROOT / "adapters/python")!r})
from pixelaudit_capture import Live
from pixelaudit_resident import serve
from PIL import Image
import numpy as np
child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(12)"],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
with Path("childs").open("a") as f:print(child.pid,file=f)
def produce():
    job=Live()
    with Image.open(job.input) as image:
        job.tensor(np.asarray(image).transpose(2,0,1)[None].astype("<f4")/255)
serve(produce)
sys.exit({status})
""")
    program.chmod(0o755)
    capture(tmp_path, 2 if status else 0, program, "result", "--resident")
    for pid in (tmp_path / "childs").read_text().splitlines():
        for _ in range(100):
            # A dead zombie may briefly await the platform reaper.
            probe = subprocess.run(
                ["ps", "-o", "state=", "-p", pid], capture_output=True, text=True
            )
            if probe.returncode or probe.stdout.lstrip().startswith("Z"):
                break
            time.sleep(0.02)
        else:
            pytest.fail("background producer survived group cleanup")


@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_interrupt_cleans_work_and_running_producer(tmp_path, sig):
    import signal
    import time
    from test_protocol import BIN

    prepare(tmp_path)
    w = tmp_path / "scratch"
    w.mkdir()
    program = faulty(tmp_path, "startup")
    p = subprocess.Popen(
        [
            BIN,
            "capture",
            "--images",
            "inputs",
            "--suite",
            "spec/suite.json",
            "--program",
            program,
            "--resident",
            "-o",
            "unfinished",
        ],
        env=dict(os.environ, TMPDIR=str(w)),
        cwd=tmp_path,
        start_new_session=True,
    )
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until and not (tmp_path / "pid").exists():
            time.sleep(0.01)
        child = int((tmp_path / "pid").read_text())
        p.send_signal(getattr(signal, sig))
        assert p.wait(timeout=5) == 2
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
        assert not (tmp_path / "unfinished").exists()
        assert not list(tmp_path.glob(".pixelaudit-*"))
        assert not list(w.glob("pa-live-*"))
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def test_middle_only_calibration_drift_is_not_hidden(tmp_path):
    # Calibrate from each image's first pixel. A cache keyed by the original
    # shape reuses the first calibration even when every output is unique.
    import hashlib, io

    def image(level, intensity):
        rgb = np.full((4, 5, 3), intensity, dtype="u1")
        rgb[:, 0, :] = level
        buf = io.BytesIO()
        Image.fromarray(rgb).save(buf, format="PNG")
        return hashlib.sha256(buf.getvalue()).hexdigest(), buf.getvalue()

    ends = [image(0, i) for i in range(48, 120)]
    first, last = min(ends), max(ends)
    middle = next(x for x in (image(19, i) for i in range(160, 220)) if first < x < last)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for i, (_, png) in enumerate([first, middle, last]):
        (inputs / f"chart-{i}.png").write_bytes(png)
    invoke(0, "init", "--images", inputs, "--width", 4, "--height", 4, "-o", tmp_path / "spec")
    p = tmp_path / "calibrate"
    p.write_text(f"""#!/usr/bin/env python3
import sys
sys.path.insert(0,{str(ROOT / "adapters/python")!r})
from PIL import Image
from pixelaudit_capture import Live
from pixelaudit_resident import serve
import numpy as np
cached=None
def produce():
    global cached
    job=Live()
    with Image.open(job.input) as image:
        rgb=np.asarray(image,dtype="<f4")
    if cached is None:
        cached=rgb[0,0,0]
    job.tensor(((rgb[:,1:,:]-cached)/255).transpose(2,0,1)[None])
serve(produce)
""")
    p.chmod(0o755)
    capture(tmp_path, 0, p, "control")
    capture(tmp_path, 2, p, "drift", "--resident")
    assert not (tmp_path / "drift").exists()
