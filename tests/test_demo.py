"""The one-command demo (document 115, option A) refuses clearly before it starts anything."""

from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("demo", ROOT / "scripts/demo.py")
assert spec is not None and spec.loader is not None
demo = importlib.util.module_from_spec(spec)
sys.modules["demo"] = demo
spec.loader.exec_module(demo)


def test_missing_parts_are_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(demo.Refused, match="Node.js 24"):
        demo.ready(None)
    monkeypatch.setattr(demo, "VITE", tmp_path / "missing.js")
    with pytest.raises(demo.Refused, match="pnpm --dir apps/web install"):
        demo.ready("node")


def test_a_used_port_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(demo, "VITE", Path(__file__))
    with socket.socket() as taken:
        taken.bind((demo.HOST, 0))
        taken.listen()
        port = taken.getsockname()[1]
        monkeypatch.setattr(demo, "SERVER", port)
        with pytest.raises(demo.Refused, match=f"Port {port} is in use"):
            demo.ready("node")


def test_files_are_never_changed_by_git_on_windows() -> None:
    assert "* -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
