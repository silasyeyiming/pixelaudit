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
