"""Exercise the example packager independently of the CI shell wrapper."""

import json
import shutil
import zipfile

import pytest
from test_live import ci, producer, project  # noqa: F401
from test_protocol import load

from examples.archive import main


def test_example_checks_in_memory_report_bindings(project):  # noqa: F811
    root = project
    before = producer(root, "before", "x[:, ::-1]")
    current = shutil.copy2(root / "good pipeline", root / "current")
    ci(root, 1, before, "baseline")
    ci(root, 0, current, "verified", prev="baseline")
    shutil.copytree(root / "ref", root / "reference")
    archive = root / "reports.zip"
    for name in ["reference/run.json", "spec/full.json", "spec/suite.json"]:
        original = root / name
        data = original.read_bytes()
        original.write_bytes(data + b" ")
        with pytest.raises(ValueError):
            main(root)
        assert not archive.exists()
        original.write_bytes(data)
    for path in ["build.json", "report.json", "analysis.json", "index.html", "changes.json"]:
        original = root / "verified" / path
        data = original.read_bytes()
        if path == "changes.json":
            change = load(original)
            change["cases"][0]["change"] = "persistent"
            original.write_text(json.dumps(change))
        else:
            shutil.copyfile(root / "baseline" / path, original)
        with pytest.raises(ValueError):
            main(root)
        assert not archive.exists()
        original.write_bytes(data)
    main(root)
    with zipfile.ZipFile(archive) as z:
        assert len(z.namelist()) == 9
        for name in z.namelist():
            assert name.endswith((".json", ".html"))
            assert z.read(name) == (root / name).read_bytes()


def test_example_verifies_every_bilingual_fallback_field_before_archiving(project):  # noqa: F811
    root = project
    before = producer(root, "before", "x[:, ::-1]")
    # A nonzero one-ULP delta is below the input threshold. It still has
    # a peak. The two first-use summaries must differ from an exact match.
    current = producer(root, "current", "np.nextafter(x, np.float32(1))")
    ci(root, 1, before, "baseline")
    ci(root, 0, current, "verified", prev="baseline")
    shutil.copytree(root / "ref", root / "reference")
    pages = [root / folder / "index.html" for folder in ("baseline", "verified")]
    control, fixed = [p.read_bytes() for p in pages]
    archive = root / "reports.zip"
    words = [
        ("<strong>PASS / 0", "<strong>DIFF / 1"),
        ("数值不同，在容差内", "数值完全相同"),
        ("Different, within tolerance", "Exactly equal"),
        ("Pixels over tolerance 0", "Pixels over tolerance 1"),
        ("最大绝对差 0.", "最大绝对差 1."),
        (" @ [", " @ [9,"),
        ("Candidate compliant", "Candidate unchecked"),
        ("Model effects untested", "Upstream stages unchecked · Model effects untested"),
        ("</noscript>", "<p>unexpected private text</p></noscript>"),
        ("</noscript>", "</noscript><noscript></noscript>"),
        ("</title>", "modified</title>"),
    ]
    for old, new in words:
        assert old.encode() in fixed
        pages[1].write_bytes(fixed.replace(old.encode(), new.encode(), 1))
        with pytest.raises(ValueError):
            main(root)
        assert not archive.exists()
    pages[1].write_bytes(fixed)
    # Identical contamination in both summaries defeats a template-only
    # comparison. Even control-only verification must reject this.
    for path, raw in zip(pages, [control, fixed], strict=True):
        path.write_bytes(raw.replace(b"Model effects untested", b"CANARY", 1))
    with pytest.raises(ValueError):
        main(root, control=True)
    with pytest.raises(ValueError):
        main(root)
    assert not archive.exists()
    pages[0].write_bytes(control)
    pages[1].write_bytes(fixed)
    main(root)
    with zipfile.ZipFile(archive) as saved:
        for path in pages:
            assert saved.read(path.relative_to(root).as_posix()) == path.read_bytes()
