"""Trusted two-run CI gate. Execute with python3 -I -B. See docs/CI.md.

Only use this copy and its adjacent contracts from a trusted, read-only kit.
Independent approvals come from protected build settings, never the candidate.
This checks one previous build and its declared change file. It does not look
up a third job or treat a digest supplied by an artifact as an approval.
"""

import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

ENGINE = "0.2.0"
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
MAX_JSON = 8 << 20
TERMINAL = ("PASS", "DIFF", "INCOMPLETE")
VIOLATIONS = {"SHAPE", "ABI", "NONFINITE", "RANGE", "GEOMETRY", "VALUE"}


class Invalid(Exception):
    pass


def require(condition):
    # The gate must still fail closed under python -O.
    if not condition:
        raise Invalid()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def valid_digest(text):
    return isinstance(text, str) and re.fullmatch("[a-f0-9]{64}", text) is not None


def pairs(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def reject(_):
    raise Invalid()


def parse(data):
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)
    require(type(obj) is dict)
    return obj


def path(name):
    value = Path(os.environ[name])
    require(value.is_absolute() and ".." not in value.parts and not value.is_symlink())
    return value


def regular(p):
    require(stat.S_ISREG(p.lstat().st_mode))
    f = os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        f.close()
        raise Invalid()
    return f


def read(file, approved=None):
    with regular(file) as stream:
        data = stream.read(MAX_JSON + 1)
    require(len(data) <= MAX_JSON)
    digest = sha(data)
    if approved is not None:
        require(digest == approved)
    return parse(data), digest


def verify_file(file, expected):
    require(valid_digest(expected))
    with regular(file) as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == expected)


def validate(schema, value):
    doc, _ = read(CONTRACTS / (schema + ".schema.json"))
    Draft202012Validator(doc).validate(value)


def fixed_reference(suite, policy, ref, pins):
    # The approved run hash covers a manifest, not the bytes of its NPY files.
    # A separate, read-only input tree is required for the duration of the job.
    spec, _ = read(suite, pins["suite_sha256"])
    settings, _ = read(policy, pins["policy_sha256"])
    run, _ = read(ref / "run.json", pins["ref_sha256"])
    for name, doc in (("suite", spec), ("policy", settings), ("run", run)):
        validate(name, doc)
    require(spec["kind"] == "captured" and run["suite_sha256"] == pins["suite_sha256"])
    sources = {case["id"]: case["source_sha256"] for case in spec["cases"]}
    require(len(sources) == len(spec["cases"]) == len(run["cases"]))
    folder = ref / "data"
    require(folder.is_dir() and not folder.is_symlink())
    seen = set()
    total = 0
    for case in run["cases"]:
        key = case["id"]
        require(key not in seen and case["source_sha256"] == sources[key])
        seen.add(key)
        stages = case["stages"]
        require("model_input" in stages)
        if settings["mode"] == "full":
            require("letterbox" in stages and "decoded" in stages and case.get("geometry"))
        for item in stages.values():
            require(re.fullmatch(r"data/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.npy", item["file"]))
            require(valid_digest(item["sha256"]))
            with regular(ref / item["file"]) as stream:
                size = os.fstat(stream.fileno()).st_size
                total += size
                require(0 < size <= 256 << 20 and total <= 16 << 30)
                require(hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"])
    return sources


def binding(folder, pins, sources, approved=None):
    require(folder.is_dir() and not folder.is_symlink())
    report, rh = read(folder / "report.json", approved[0] if approved else None)
    build, bh = read(folder / "build.json", approved[1] if approved else None)
    validate("report", report)
    require(report["engine_version"] == ENGINE and report["scope"] == "captured")
    require(type(report["exit_code"]) is int and report["exit_code"] in range(3))
    require(report["status"] == TERMINAL[report["exit_code"]])
    require(build["format"] == "pixelaudit.build/1" and build["report_sha256"] == rh)
    capture = build["capture"]
    identity = capture["identity"]
    require(capture["run_sha256"] == report["cand_sha256"])
    require(valid_digest(identity["program_sha256"]))
    require(valid_digest(build["ref_sha256"]))
    for field, value in pins.items():
        require(report[field] == value == (identity if field == "suite_sha256" else build)[field])
    canonical = (
        json.dumps(identity, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode()
    require(report["cand_id"] == "ci-live-" + sha(canonical)[:56])
    challenges = set()
    for case, entry in zip(report["cases"], identity["cases"], strict=True):
        require(case["id"] == entry["id"])
        require(sources[entry["id"]] == entry["source_sha256"])
        require(
            all(
                valid_digest(entry[k]) for k in ("source_sha256", "challenge", "model_input_sha256")
            )
        )
        require(entry["challenge"] not in challenges)
        challenges.add(entry["challenge"])
    require(
        len({entry["id"] for entry in identity["cases"]}) == len(sources) == len(identity["cases"])
    )
    prior = build["previous_build_sha256"]
    ch = build["changes_sha256"]
    change_file = folder / "changes.json"
    diff = None
    if prior is None:
        require(ch is None and not os.path.lexists(change_file))
    else:
        require(valid_digest(prior) and valid_digest(ch))
        diff, _ = read(change_file, ch)
        validate("changes", diff)
        require(diff["current_sha256"] == rh)
        require([c["id"] for c in report["cases"]] == [c["id"] for c in diff["cases"]])
    return report, rh, build, bh, identity, challenges, diff


def expected_counts(report):
    rows = report["cases"]
    return dict(
        total=len(rows),
        passed=sum(r["status"] == "PASS" for r in rows),
        incomplete=sum(r["status"] == "INCOMPLETE" for r in rows),
        confirmed_diff=sum(r["first_diff"] is not None for r in rows),
        input_diff=sum(
            bool(VIOLATIONS.intersection(r["stages"]["model_input"]["codes"])) for r in rows
        ),
        incomplete_with_diff=sum(
            r["status"] == "INCOMPLETE" and r["first_diff"] is not None for r in rows
        ),
    )


def execute():
    env = os.environ
    mode = env["RUN_MODE"]
    require(mode in {"baseline", "recheck"})
    cli, program = path("PIXELAUDIT_BIN"), path("BUILT_PROGRAM")
    suite, policy, ref, images = (path(k) for k in ("SUITE", "POLICY", "FIXED_REF", "IMAGES"))
    out, log = path("OUT"), path("LOG")
    require(not os.path.lexists(out) and not os.path.lexists(log))
    previous = path("PREVIOUS_DIR") if mode == "recheck" else None
    for root in [images, ref] + ([previous] if previous is not None else []):
        require(root.is_dir())
        for dest in (out, log):
            require(not dest.resolve().is_relative_to(root.resolve()))
    require(out.resolve() != log.resolve())
    pins = {k: env[k.upper()] for k in ("suite_sha256", "policy_sha256", "ref_sha256")}
    required = {
        cli: env["PIXELAUDIT_SHA256"],
        program: env["BUILT_SHA256"],
        suite: pins["suite_sha256"],
        policy: pins["policy_sha256"],
        ref / "run.json": pins["ref_sha256"],
    }
    require(len(required) == 5)
    for file, digest in required.items():
        verify_file(file, digest)
    require(os.access(cli, os.X_OK) and os.access(program, os.X_OK))
    sources = fixed_reference(suite, policy, ref, pins)
    # Validate all independently approved historical members before any process.
    job = {"revision": env["REVISION"], "job_id": env["JOB_ID"]}
    prior = None
    approved = None
    if previous is not None:
        approved = (env["PREVIOUS_REPORT_SHA256"], env["PREVIOUS_BUILD_SHA256"])
        prior = binding(previous, pins, sources, approved)
        require(prior[0]["exit_code"] in (0, 1) and prior[4]["job"]["job_id"] != job["job_id"])
    args = [
        cli,
        "ci",
        "--answer=3",
        "--suite",
        suite,
        "--policy",
        policy,
        "--images",
        images,
        "--ref",
        ref,
        "--program",
        program,
        "--program-sha256",
        env["BUILT_SHA256"],
        "--revision",
        job["revision"],
        "--job-id",
        job["job_id"],
        "--out",
        out,
    ]
    if previous is not None:
        args.extend(["--previous", previous / "report.json"])
    log.mkdir(mode=0o700)
    with (log / "answer.json").open("xb") as stdout, (log / "diagnostics").open("xb") as stderr:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            env=dict(env, PIXELAUDIT_REQUIRE_BUILD="1"),
        )
    rc = result.returncode
    with (log / "exit-code").open("x") as stream:
        stream.write(str(rc) + "\n")
    require(rc in (0, 1, 2))
    with regular(log / "answer.json") as stream:
        raw = stream.read(MAX_JSON + 1)
    require(len(raw) <= MAX_JSON and raw.count(b"\n") == 1 and raw.endswith(b"\n"))
    answer = parse(raw)
    validate("answer-v3", answer)
    require(answer["command"] == "ci" and answer["operation_status"] == "OK")
    require(answer["checks"]["build"] == "LIVE_VERIFIED" and answer["engine_version"] == ENGINE)
    require(type(answer["exit_code"]) is int and answer["exit_code"] == rc)
    require(
        answer["status"] == TERMINAL[rc]
        and answer["decision"] == ("HOLD" if rc else "PASS_IN_SCOPE")
    )
    for file, digest in required.items():
        verify_file(file, digest)
    if previous is not None:
        binding(previous, pins, sources, approved)
    report, rh, build, bh, identity, challenges, diff = binding(out, pins, sources)
    require(report["exit_code"] == rc and answer["mode"] == report["mode"])
    require(answer["summary"] == expected_counts(report))
    require(answer["report_sha256"] == rh and answer["build_sha256"] == bh)
    require(answer["revision"] == job["revision"] and identity["job"] == job)
    require(answer["job_id_sha256"] == sha(job["job_id"].encode()))
    require(answer["program_sha256"] == identity["program_sha256"] == required[program])
    require(all(answer[k] == value for k, value in pins.items()))
    require(answer["checks"]["history"] == ("REPORT_ONLY" if prior else "NONE"))
    require(
        answer["previous_build_sha256"]
        == build["previous_build_sha256"]
        == (prior[3] if prior else None)
    )
    require(answer["changes_sha256"] == build["changes_sha256"])
    if prior is not None:
        require(diff["previous_sha256"] == prior[1] and challenges.isdisjoint(prior[5]))
    return rc


if __name__ == "__main__":
    os.umask(0o077)
    try:
        verdict = execute()
    except Exception:
        # No paths, supplied arguments, identifiers or exception strings on shared logs.
        raise SystemExit(2) from None
    raise SystemExit(verdict)
