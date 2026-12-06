"""Local certificate authority for the production API on the owner's PC (decision P1).

Creates, in a directory outside the repository:

* ``ca.crt`` / ``ca.key``: a CA certificate (P-256, 2 years, path length 0, may sign
  server certificates only) whose key never leaves that directory;
* ``api.crt`` / ``api.key``: a server certificate for ``localhost`` (90 days,
  serverAuth only, signed by that CA) for the ``api`` service.

The owner imports ``ca.crt`` into the browser or Windows trust store themselves;
this script changes no trust store. Re-running refuses to overwrite an existing CA;
``--renew-server`` issues a new server certificate from the existing CA. Private keys
are written with mode 0600 where the platform supports it. Output: paths and the CA
SHA-256 fingerprint only.

    python scripts/deploy/local_ca.py --out %USERPROFILE%\\EmailMonitor-secrets\\tls
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

REPOSITORY = Path(__file__).resolve().parents[2]
CA_DAYS = 730
SERVER_DAYS = 90
SERVER_NAME = "localhost"


def _write(path: Path, data: bytes, *, private: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600 if private else 0o644)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def _key_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _name(common: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "EmailMonitor local"),
            x509.NameAttribute(NameOID.COMMON_NAME, common),
        ]
    )


def create_ca(out: Path, now: datetime) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name("EmailMonitor local CA"))
        .issuer_name(_name("EmailMonitor local CA"))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        # The CA can only vouch for this one name, even if its key leaked.
        .add_extension(
            x509.NameConstraints(
                permitted_subtrees=[x509.DNSName(SERVER_NAME)], excluded_subtrees=None
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write(out / "ca.key", _key_pem(key), private=True)
    _write(out / "ca.crt", certificate.public_bytes(serialization.Encoding.PEM), private=False)
    return certificate, key


def issue_server(
    out: Path, ca: x509.Certificate, ca_key: ec.EllipticCurvePrivateKey, now: datetime
) -> x509.Certificate:
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name(SERVER_NAME))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=SERVER_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER_NAME)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    for name in ("api.key", "api.crt"):
        (out / name).unlink(missing_ok=True)
    _write(out / "api.key", _key_pem(key), private=True)
    _write(out / "api.crt", certificate.public_bytes(serialization.Encoding.PEM), private=False)
    return certificate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local CA and localhost certificate (P1)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--renew-server", action="store_true")
    options = parser.parse_args(argv)
    out = options.out.resolve()
    if out == REPOSITORY or REPOSITORY in out.parents:
        print(json.dumps({"refused": "output_inside_repository"}))
        return 2
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    if options.renew_server:
        if not (out / "ca.crt").is_file() or not (out / "ca.key").is_file():
            print(json.dumps({"refused": "ca_missing"}))
            return 2
        ca = x509.load_pem_x509_certificate((out / "ca.crt").read_bytes())
        loaded = serialization.load_pem_private_key((out / "ca.key").read_bytes(), None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey):
            print(json.dumps({"refused": "ca_key_invalid"}))
            return 2
        ca_key = loaded
    else:
        if any((out / name).exists() for name in ("ca.crt", "ca.key", "api.crt", "api.key")):
            print(json.dumps({"refused": "ca_exists"}))
            return 2
        ca, ca_key = create_ca(out, now)
    server = issue_server(out, ca, ca_key, now)
    print(
        json.dumps(
            {
                "ca_certificate": str(out / "ca.crt"),
                "server_certificate": str(out / "api.crt"),
                "server_key": str(out / "api.key"),
                "server_name": SERVER_NAME,
                "server_not_after": server.not_valid_after_utc.isoformat(timespec="seconds"),
                "ca_sha256": ca.fingerprint(hashes.SHA256()).hex(":"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
