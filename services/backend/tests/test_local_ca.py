"""WP-1.5e: local CA for the owner's PC (decision P1). No trust store is touched."""

from __future__ import annotations

import importlib.util
import json
import ssl
import stat
import sys
from pathlib import Path
from types import ModuleType

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "deploy" / "local_ca.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("local_ca", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["local_ca"] = module
    spec.loader.exec_module(module)
    return module


def test_ca_and_localhost_certificate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    local_ca = load()
    assert local_ca.main(["--out", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["server_name"] == "localhost" and len(report["ca_sha256"]) == 95
    ca = x509.load_pem_x509_certificate((tmp_path / "ca.crt").read_bytes())
    server = x509.load_pem_x509_certificate((tmp_path / "api.crt").read_bytes())
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    constraints = ca.extensions.get_extension_for_class(x509.NameConstraints).value
    assert constraints.permitted_subtrees == [x509.DNSName("localhost")]
    assert server.issuer == ca.subject
    assert server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value == (
        x509.SubjectAlternativeName([x509.DNSName("localhost")])
    )
    usage = server.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert (server.not_valid_after_utc - server.not_valid_before_utc).days <= 91
    if sys.platform != "win32":
        for name in ("ca.key", "api.key"):
            assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    # A client that trusts only this CA accepts the server certificate for localhost.
    context = ssl.create_default_context(cafile=str(tmp_path / "ca.crt"))
    context.load_verify_locations(cafile=str(tmp_path / "ca.crt"))
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(tmp_path / "api.crt", tmp_path / "api.key")


def test_existing_ca_is_never_overwritten_and_server_can_be_renewed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local_ca = load()
    assert local_ca.main(["--out", str(tmp_path)]) == 0
    ca_before = (tmp_path / "ca.crt").read_bytes()
    server_before = (tmp_path / "api.crt").read_bytes()
    capsys.readouterr()
    assert local_ca.main(["--out", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out) == {"refused": "ca_exists"}
    assert local_ca.main(["--out", str(tmp_path), "--renew-server"]) == 0
    assert (tmp_path / "ca.crt").read_bytes() == ca_before
    assert (tmp_path / "api.crt").read_bytes() != server_before


def test_output_inside_the_repository_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    local_ca = load()
    assert local_ca.main(["--out", str(SCRIPT.parents[2] / "tmp-tls")]) == 2
    assert json.loads(capsys.readouterr().out) == {"refused": "output_inside_repository"}
    assert not (SCRIPT.parents[2] / "tmp-tls").exists()
