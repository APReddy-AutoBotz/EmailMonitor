"""Third-party notices inventory (WP-7.3, decision D7)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "selfhost_notices", ROOT / "scripts/selfhost/notices.py"
)
assert spec is not None and spec.loader is not None
notices = importlib.util.module_from_spec(spec)
sys.modules["selfhost_notices"] = notices
spec.loader.exec_module(notices)


def test_inventory_lists_python_web_and_images(tmp_path: Path) -> None:
    modules = tmp_path / "node_modules"
    for name, licence in (("left-pad", "MIT"), ("@scope/thing", None)):
        folder = modules / name
        folder.mkdir(parents=True)
        body = {"name": name, "version": "1.0.0"} | ({"license": licence} if licence else {})
        (folder / "package.json").write_text(json.dumps(body))
    python = notices.python_packages()
    assert any(name.lower() == "pytest" and licence for name, _, licence in python)
    text = notices.render(
        [
            ("Python", python),
            ("Web", notices.web_packages(modules)),
            ("Images", notices.images(ROOT / "deploy/compose/compose.yaml")),
        ]
    )
    assert "| left-pad | 1.0.0 | MIT |" in text
    assert "| postgres | 17.11-bookworm | PostgreSQL License |" in text
    assert "GPL-2.0-or-later (Squid)" in text
    assert "- Web: @scope/thing 1.0.0" in text.split("## Needs review", 1)[1]


def test_inventory_is_written_only_outside_the_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert notices.main(["--out", str(ROOT / "notices.md")]) == 2
    assert not (ROOT / "notices.md").exists()
    assert notices.main(["--out", str(tmp_path / "notices.md")]) == 0
    assert (tmp_path / "notices.md").read_text().startswith("# Third-party notices inventory")
    capsys.readouterr()
