"""The self-host lifecycle dry run (document 99): its compose adapter and refusals.

The end-to-end run (two real PostgreSQL clusters) is the ``selfhost-dry-run`` CI
workflow; here a fake cluster records what each ops step would run.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "selfhost"))
spec = importlib.util.spec_from_file_location(
    "selfhost_dry_run", ROOT / "scripts/selfhost/dry_run.py"
)
assert spec is not None and spec.loader is not None
dry_run = importlib.util.module_from_spec(spec)
sys.modules["selfhost_dry_run"] = dry_run
spec.loader.exec_module(dry_run)
ops = dry_run.ops


def fake_cluster(seen: list[tuple[list[str], bytes | None]]) -> object:
    def tool(argv: list[str], stdin: bytes | None) -> bytes:
        seen.append((argv, stdin))
        return b"t\n"

    return dry_run.Cluster("fake", 1, lambda: None, tool)


def test_adapter_maps_compose_steps_to_the_cluster(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[list[str], bytes | None]] = []
    migrated: list[str] = []
    monkeypatch.setattr(dry_run, "migrate", lambda cluster, revision: migrated.append(revision))
    adapter = dry_run.Adapter(fake_cluster(seen))
    assert adapter(ops.psql("emailmonitor", "SELECT 1"), None, None) == b"t\n"
    assert seen[-1][0][:3] == ["psql", "-U", "postgres"]
    adapter(ops.compose("exec", "-T", "postgres", "pg_restore", "-d", "x"), None, b"dump")
    assert seen[-1] == (["pg_restore", "-d", "x"], b"dump")
    adapter(["env", "EM_VERSION=1.0.0"] + ops.compose("run", "--rm", "migrate"), None, None)
    adapter(ops.compose("stop", "api"), None, None)
    adapter(ops.compose("up", "-d"), None, None)
    assert migrated == ["head"]
    assert adapter.log[-2:] == ["stop (recorded, not run)", "up (recorded, not run)"]
    out = tmp_path / "file"
    assert adapter(ops.compose("exec", "-T", "postgres", "pg_dump"), out, None) == b""
    assert out.read_bytes() == b"t\n" and out.stat().st_mode & 0o077 == 0
    with pytest.raises(dry_run.DryRunFailed):
        adapter(["rm", "-rf", "/"], None, None)
    with pytest.raises(dry_run.DryRunFailed):
        adapter(ops.compose("down", "-v"), None, None)


def test_unknown_revision_and_missing_bin_are_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        dry_run.main(["--mode", "local", "--from-revision", "9999_none"])
    with pytest.raises(SystemExit):
        dry_run.main(["--mode", "local"])
    assert "--bin" in capsys.readouterr().err


def test_seed_is_synthetic_only() -> None:
    names = [name for _, name in dry_run.TENANTS]
    assert all(name.startswith("Synthetic") for name in names)
    assert "@" not in repr(dry_run.TENANTS)
