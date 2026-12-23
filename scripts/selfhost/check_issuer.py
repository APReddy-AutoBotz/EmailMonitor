"""Stand-in sign-in service for ``install_acceptance.py``. Test only, never installed.

It takes the place of the egress proxy in the throwaway test project: it accepts
``CONNECT issuer.example.test:443`` and answers that one name itself, with a key and
certificate made at start. The code it exchanges is made by the test, which plays the
browser: base64url JSON with the account, the nonce and the PKCE challenge.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import socketserver
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from jwt.algorithms import RSAAlgorithm

HOST = "issuer.example.test"
ISSUER = f"https://{HOST}"
CLIENT = "install-check-client"
SECRET = "install-check-only"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def certificate(folder: Path) -> ssl.SSLContext:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = dt.datetime.now(dt.UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(KEY.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(KEY, hashes.SHA256())
    )
    pair = Path("/tmp/issuer.pem")  # noqa: S108 - the container's own tmpfs
    pem = made.public_bytes(serialization.Encoding.PEM)
    pair.write_bytes(
        KEY.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + pem
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pair)
    (folder / "issuer.crt").write_bytes(pem)
    return context


class Issuer(BaseHTTPRequestHandler):
    def reply(self, status: int, document: object) -> None:
        body = json.dumps(document).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/.well-known/openid-configuration":
            self.reply(
                200,
                {
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/keys",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        elif self.path == "/keys":
            key = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
            self.reply(200, {"keys": [{**key, "kid": "check", "use": "sig", "alg": "RS256"}]})
        else:
            self.reply(404, {})

    def do_POST(self) -> None:
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        code = json.loads(base64.urlsafe_b64decode(form["code"][0]))
        verifier = form["code_verifier"][0].encode()
        proof = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).rstrip(b"=").decode()
        basic = base64.b64encode(f"{CLIENT}:{SECRET}".encode()).decode()
        known = form.get("client_secret") == [SECRET] or (
            self.headers.get("Authorization") == f"Basic {basic}"
        )
        if self.path != "/token" or proof != code["challenge"] or not known:
            self.reply(400, {"error": "invalid_grant"})
            return
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT,
            "sub": code["subject"],
            "nonce": code["nonce"],
            "iat": now,
            "exp": now + 300,
        }
        token = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "check"})
        self.reply(200, {"id_token": token, "access_token": "unused", "token_type": "Bearer"})

    def log_message(self, *_: object) -> None:
        """Codes and tokens stay out of the log."""


class Proxy(socketserver.StreamRequestHandler):
    context: ssl.SSLContext

    def handle(self) -> None:
        target = self.rfile.readline(1024).split()
        while self.rfile.readline(4096).strip():
            pass
        if target[:2] != [b"CONNECT", f"{HOST}:443".encode()]:
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        with self.context.wrap_socket(self.connection, server_side=True) as secured:
            Issuer(secured, self.client_address, self.server)  # type: ignore[arg-type]


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    Proxy.context = certificate(Path(sys.argv[1]))
    with Server(("0.0.0.0", 3128), Proxy) as server:  # noqa: S104 - test network only
        server.serve_forever()
