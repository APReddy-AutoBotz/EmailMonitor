"""Self-host operations (WP-7.1): release, backup, restore, upgrade plans and the API
health check. Docker is never called: a fake runner records each command.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import ssl
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "backend" / "src"))
spec = importlib.util.spec_from_file_location("selfhost_ops", ROOT / "scripts/selfhost/ops.py")
assert spec is not None and spec.loader is not None
ops = importlib.util.module_from_spec(spec)
sys.modules["selfhost_ops"] = ops
spec.loader.exec_module(ops)

from emailmonitor.runtime.healthcheck import check_api  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 3, 0, tzinfo=dt.UTC)
HEAD = ops.known_revisions()[-1]


class Fake:
    def __init__(self, replies: dict[str, bytes] | None = None) -> None:
        self.calls: list[tuple[list[str], Path | None, bytes | None]] = []
        self.replies = replies or {}

    def __call__(self, argv: list[str], stdout: Path | None, stdin: bytes | None) -> bytes:
        self.calls.append((argv, stdout, stdin))
        if stdout is not None:
            stdout.write_bytes(b"dump of " + argv[argv.index("postgres", 8) + 1].encode())
            stdout.chmod(0o600)
        for key, value in self.replies.items():
            if key in " ".join(argv):
                return value
        return b""


@pytest.fixture
def secrets(tmp_path: Path) -> Path:
    folder = tmp_path / "secrets"
    folder.mkdir()
    (folder / "admin_database_url").write_text(
        "postgresql+pg8000://postgres:synthetic@postgres:5432/emailmonitor\n", encoding="ascii"
    )
    return folder


def test_release_tags_a_checked_version() -> None:
    ((label, argv),) = ops.release("1.2.0").steps
    assert label == "build emailmonitor-app:1.2.0"
    assert argv[0] == "docker" and argv[-2:] == ["build", "api"]
    assert ops.release("1.2.0").version == "1.2.0"
    with pytest.raises(ops.Refused):
        ops.release("latest; rm -rf /")


def test_backup_writes_private_files_with_digests(secrets: Path, tmp_path: Path) -> None:
    run = Fake({"alembic_version": HEAD.encode() + b"\n"})
    target = ops.backup(secrets, tmp_path / "backups", run, NOW, "1.0.0", dry=False)
    assert target.name == "em-backup-20261210T030000Z"
    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["schema_revision"] == HEAD and manifest["database"] == "emailmonitor"
    for name in ("roles.sql", "database.dump", "manifest.json"):
        assert stat.S_IMODE((target / name).stat().st_mode) == 0o600
        if name != "manifest.json":
            assert manifest["files"][name] == ops.sha256(target / name)
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    dump = next(argv for argv, out, _ in run.calls if out and out.name == "database.dump")
    assert dump[-6:] == ["pg_dump", "-U", "postgres", "-Fc", "-d", "emailmonitor"]
    with pytest.raises(ops.Refused, match="outside the repository"):
        ops.backup(secrets, ROOT / "backups", run, NOW, "1.0.0", dry=False)
    with pytest.raises(FileExistsError):
        ops.backup(secrets, tmp_path / "backups", run, NOW, "1.0.0", dry=False)


def _archive(secrets: Path, tmp_path: Path, revision: str = HEAD) -> Path:
    run = Fake({"alembic_version": revision.encode()})
    target = ops.backup(secrets, tmp_path / "b", run, NOW, "1.0.0", dry=False)
    (target / "roles.sql").chmod(0o600)
    (target / "roles.sql").write_bytes(
        b"CREATE ROLE postgres;\nALTER ROLE postgres WITH SUPERUSER;\n"
        b"CREATE ROLE emailmonitor_owner;\n"
    )
    manifest = json.loads((target / "manifest.json").read_text())
    manifest["files"]["roles.sql"] = ops.sha256(target / "roles.sql")
    manifest["schema_revision"] = revision
    (target / "manifest.json").write_text(json.dumps(manifest))
    return Path(target)


def test_restore_checks_digests_version_and_an_empty_database(
    secrets: Path, tmp_path: Path
) -> None:
    archive = _archive(secrets, tmp_path)
    with pytest.raises(ops.Refused, match="--confirm"):
        ops.restore(secrets, archive, Fake(), confirm=False, dry=False)
    busy = Fake({"pg_database": b"1", "to_regclass": b"f"})
    with pytest.raises(ops.Refused, match="fresh volume"):
        ops.restore(secrets, archive, busy, confirm=True, dry=False)
    alone = Fake({"pg_database": b"0", "to_regclass": b"t", "service_login_safe": b"1"})
    with pytest.raises(ops.Refused, match="no usable login"):
        ops.restore(secrets, archive, alone, confirm=True, dry=False)
    assert not any(argv[-2:] == ["up", "-d"] for argv, _, _ in alone.calls)
    run = Fake({"pg_database": b"0", "to_regclass": b"t", "service_login_safe": b"0"})
    ops.restore(secrets, archive, run, confirm=True, dry=False)
    assert any("createdb -U postgres emailmonitor" in " ".join(a) for a, _, _ in run.calls)
    roles = next(stdin for argv, _, stdin in run.calls if argv[-2:] == ["-f", "-"])
    assert roles == b"CREATE ROLE emailmonitor_owner;"
    data = next(stdin for argv, _, stdin in run.calls if "pg_restore" in argv)
    assert data == (archive / "database.dump").read_bytes()
    last = [argv for argv, _, _ in run.calls[-5:]]
    assert last[0][-3:] == ["run", "--rm", "migrate"] and last[4][-2:] == ["up", "-d"]
    assert [argv[-1] for argv in last[1:4]] == [ops.REBIND, ops.UNBOUND, ops.PAUSE]

    (archive / "database.dump").write_bytes(b"tampered")
    with pytest.raises(ops.Refused, match="damaged"):
        ops.restore(secrets, archive, Fake(), confirm=True, dry=False)
    newer = _archive(secrets, tmp_path / "n", "9999_future")
    with pytest.raises(ops.Refused, match="newer release"):
        ops.restore(secrets, newer, Fake(), confirm=True, dry=False)


def test_upgrade_backs_up_then_migrates_forward_and_waits_for_health(
    secrets: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    installed = tmp_path / "compose"
    installed.mkdir()
    settings = installed / ".env"
    settings.write_text("EM_POSTGRES_PASSWORD=synthetic\nEM_VERSION=1.0.0\n", encoding="utf-8")
    monkeypatch.setattr(ops, "COMPOSE", installed)
    # setenv first, so the version the command sets is undone after the test.
    monkeypatch.setenv("EM_VERSION", "")
    run = Fake({"alembic_version": HEAD.encode()})
    code = ops.main(
        ["upgrade", "--secrets", str(secrets), "--version", "1.1.0", "--backup-out", str(tmp_path)],
        run,
    )
    assert code == 0
    steps = [line[2:] for line in capsys.readouterr().out.splitlines() if line.startswith("# ")]
    assert steps == [
        "build emailmonitor-app:1.1.0",
        "stop the application",
        "migrate forward",
        "start the new version",
        "wait for the API health check",
    ]
    assert run.calls[1][1] is not None and run.calls[1][1].name == "roles.sql"  # backup first
    # No ``env`` program: it does not exist on Windows.
    assert all(argv[0] == "docker" for argv, _, _ in run.calls)
    assert os.environ["EM_VERSION"] == "1.1.0"
    (manifest,) = tmp_path.glob("em-backup-*/manifest.json")
    assert json.loads(manifest.read_text())["image_version"] == "1.0.0"
    assert settings.read_text() == "EM_POSTGRES_PASSWORD=synthetic\nEM_VERSION=1.1.0\n"
    assert (
        ops.main(
            ["upgrade", "--secrets", str(secrets), "--version", "x", "--backup-out", str(tmp_path)],
            run,
        )
        == 2
    )


def _certificate(tmp_path: Path, name: str) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1))
        .not_valid_after(dt.datetime.now(dt.UTC) + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = tmp_path / f"{name}.crt", tmp_path / f"{name}.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def test_health_check_pins_the_mounted_certificate(tmp_path: Path) -> None:
    served, key = _certificate(tmp_path, "api")
    other, _ = _certificate(tmp_path, "other")
    status = {"code": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"status": "ok"}).encode()
            self.send_response(status["code"] if self.path == "/healthz" else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(served, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        assert check_api("127.0.0.1", port, served) is True
        assert check_api("127.0.0.1", port, other) is False
        status["code"] = 503
        assert check_api("127.0.0.1", port, served) is False
    finally:
        server.shutdown()
    done = subprocess.run(
        [sys.executable, "-m", "emailmonitor.runtime.healthcheck", "api", "--port", str(port),
         "--certificate", str(served)],
        capture_output=True, text=True, check=False, timeout=30,
        env={"PYTHONPATH": str(ROOT / "services" / "backend" / "src")},
    )  # fmt: skip
    assert (done.returncode, done.stdout.strip()) == (1, "unhealthy")
