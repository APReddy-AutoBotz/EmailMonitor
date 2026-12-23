"""The one-command demo (document 115, option A) refuses clearly before it starts anything."""

from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("demo", ROOT / "scripts/demo.py")
assert spec is not None and spec.loader is not None
demo = importlib.util.module_from_spec(spec)
sys.modules["demo"] = demo
spec.loader.exec_module(demo)


def test_missing_parts_are_named() -> None:
    with pytest.raises(demo.Refused, match="Node.js 24"):
        demo.ready(None)
    with pytest.raises(demo.Refused, match="npx is missing"):
        demo.install(None)


def test_a_used_port_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as taken:
        taken.bind((demo.HOST, 0))
        taken.listen()
        port = taken.getsockname()[1]
        monkeypatch.setattr(demo, "SERVER", port)
        with pytest.raises(demo.Refused, match=f"Port {port} is in use"):
            demo.ready("node")


def test_the_screens_are_installed_once_and_after_an_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vite = tmp_path / "node_modules" / "vite.js"
    monkeypatch.setattr(demo, "WEB", tmp_path)
    monkeypatch.setattr(demo, "VITE", vite)
    (tmp_path / "package.json").write_text('{"packageManager": "pnpm@11.25.0"}', encoding="utf-8")
    lock = tmp_path / "pnpm-lock.yaml"
    lock.touch()
    commands: list[list[str]] = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        vite.parent.mkdir(exist_ok=True)
        vite.touch()
        (vite.parent / ".modules.yaml").touch()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(demo.subprocess, "run", run)
    assert not demo.installed()
    demo.install("npx")
    assert commands == [["npx", "--yes", "pnpm@11.25.0", "install", "--frozen-lockfile"]]
    assert demo.installed()
    later = lock.stat().st_mtime + 60
    os.utime(lock, (later, later))
    assert not demo.installed()


def test_files_are_never_changed_by_git_on_windows() -> None:
    assert "* -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
