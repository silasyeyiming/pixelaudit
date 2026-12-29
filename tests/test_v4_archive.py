"""The CI archive validates both handoffs independently of the formal report hash."""

import json
from zipfile import ZipFile

from test_v3_ci import REVISION, SECRET, check_summary, run_ci
from test_v3_ci import checkout as checkout

from examples.archive import main
from integration.public.assertions import sha, views

PREFIX = b'<script id="payload" type="application/json">'


def alter(document, edits):
    before, tail = document.split(PREFIX)
    payload, after = tail.split(b"</script>", 1)
    (view,) = json.loads(payload)
    for path, value in edits.items():
        *parents, key = path.split(".")
        obj = view
        for step in parents:
            obj = obj[int(step) if step.isdigit() else step]
        obj[key] = value
    encoded = json.dumps([view], ensure_ascii=False, separators=(",", ":")).encode()
    return before + PREFIX + encoded + b"</script>" + after


def test_ci_rejects_untrusted_handoffs_on_the_control_and_current_build(checkout):
    proc, job = run_ci(checkout)
    check_summary(job, proc, 0, "DIFF", "PASS", "created")
    archive = job / "reports.zip"
    with ZipFile(archive) as bundle:
        assert len(bundle.namelist()) == 9
        for folder, status in (("baseline", "DIFF"), ("verified", "PASS")):
            name = f"{folder}/index.html"
            assert bundle.read(name) == (job / name).read_bytes()
            (view,) = views(job / name)
            brief = view["agent"]
            assert brief["build_bound"] is True and brief["status"] == status
            assert brief["report_sha256"] == sha(bundle.read(f"{folder}/report.json"))
            assert len(view["case_steps"]) == 1
    archive.unlink()
    anchor = main(job, control=True)
    options = dict(revision=REVISION, run_id="6789.3", anchor=anchor)

    # Recompute the control anchor after each baseline mutation. Rejection must
    # come from validating that document, not comparing it with the old bytes.
    common = [
        {"agent.command_line": SECRET},
        {"agent.redacted": False},
        {"agent.report_sha256": "0" * 64},
        {"agent.build_bound": False},
        {"agent.build_bound": 1},  # True == 1 under plain Python dict equality.
        {"agent.summary.total": True},
        {"agent.summary.incomplete": 1},
        {"agent.skipped.model_input": 1},
        {"agent.omitted_cases": 1},
        {"agent.scope_note": SECRET},
        {"agent.next_step": SECRET},
        {"case_steps": []},
        {"case_steps": [SECRET]},
    ]
    control = job / "baseline"
    analysis = control / "analysis.json"
    saved = analysis.read_bytes()
    details = json.loads(saved)
    (key,) = details["cases"]
    (region,) = details["cases"][key]["model_input"]["regions"]
    # All pixels in this rectangle differ. The first cannot be outside it
    # or to the right of the top-left pixel, even if both summaries agree.
    assert region["bbox_xyxy"] == [0, 160, 640, 640]
    assert region["different_pixels"] == 640 * 480
    control_only = [
        {"agent.cases.0.id": SECRET},
        {"agent.cases.0.sample": 2},
        {"agent.cases.0.next_step": SECRET},
        {"agent.cases.0.stages.model_input.metrics.pixels": [1, 2, 3]},
        {"agent.cases.0.stages.model_input.metrics.different_pixels": 0},
        {"agent.cases.0.focus.model_input.first_at_xyc": [0, 0, 0]},
        {"agent.cases.0.focus.model_input.peak_region.different_elements": 0},
        {"agent.next_step": SECRET, "agent.cases.0.next_step": SECRET, "case_steps": [SECRET]},
    ]
    for first in ([0, 0, 0], [1, 160, 0]):
        control_only.append(
            {
                "agent.cases.0.focus.model_input.first_at_xyc": first,
                f"preview.items.{key}/model_input.first": first,
            }
        )
    current_only = [
        {"agent.changes.resolved": 0, "agent.changes.unverified": 1},
        {"agent.environment_change_count": 999},
        {"agent.next_step": SECRET, "case_steps": [SECRET]},
    ]
    accepted = []
    for folder, extra in (("baseline", control_only), ("verified", current_only)):
        target = job / folder / "index.html"
        original = target.read_bytes()
        for edits in common + extra:
            changed = alter(original, edits)
            assert changed != original
            target.write_bytes(changed)
            try:
                if folder == "baseline":
                    main(job, control=True)
                else:
                    main(job, **options)
            except ValueError:
                assert not archive.exists()
            else:
                accepted.append((folder, edits))
                archive.unlink(missing_ok=True)
            finally:
                target.write_bytes(original)
    # A matching but ill-typed total in analysis.json is not a second witness.
    details["summary"]["total"] = True
    target = control / "index.html"
    original = target.read_bytes()
    analysis.write_text(json.dumps(details))
    target.write_bytes(alter(original, {"agent.summary.total": True}))
    try:
        main(job, control=True)
    except ValueError:
        assert not archive.exists()
    else:
        accepted.append(("both", {"summary.total": True}))
    finally:
        analysis.write_bytes(saved)
        target.write_bytes(original)
    assert not accepted
    main(job, **options)
    assert archive.is_file()
