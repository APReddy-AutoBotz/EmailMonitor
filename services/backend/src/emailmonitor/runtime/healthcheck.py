"""Container health check for the production API (WP-7.1).

    python -m emailmonitor.runtime.healthcheck api [--port 8443]

Opens TLS to the API inside its own container and requires that the server presents
exactly the certificate mounted at ``/run/secrets/api_certificate`` (a pin on the
whole certificate, so no trust store or host name is involved), then asks for
``/healthz`` and expects ``200`` with ``"status": "ok"``. Prints one word and exits
0 when healthy, 1 otherwise. It reads no other secret and sends nothing else.
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import ssl
import sys
from pathlib import Path

CERTIFICATE = Path("/run/secrets/api_certificate")
TIMEOUT = 4.0


def pinned_der(path: Path) -> bytes:
    return ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii"))


def check_api(host: str, port: int, certificate: Path, timeout: float = TIMEOUT) -> bool:
    expected = pinned_der(certificate)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # Identity is checked below by comparing the whole certificate with the pin.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname="localhost") as tls:
            if tls.getpeercert(binary_form=True) != expected:
                return False
            connection = http.client.HTTPConnection(host, port, timeout=timeout)
            connection.sock = tls
            connection.request("GET", "/healthz", headers={"Host": "localhost"})
            response = connection.getresponse()
            if response.status != 200:
                return False
            body = json.loads(response.read(4096) or b"{}")
            return isinstance(body, dict) and body.get("status") == "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="emailmonitor.runtime.healthcheck")
    parser.add_argument("service", choices=["api"])
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--certificate", type=Path, default=CERTIFICATE)
    arguments = parser.parse_args(argv)
    try:
        healthy = check_api("127.0.0.1", arguments.port, arguments.certificate)
    except (OSError, ValueError, http.client.HTTPException):
        healthy = False
    print("healthy" if healthy else "unhealthy")
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
