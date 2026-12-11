"""Egress probe executed INSIDE a running EmailMonitor container (stdlib only).

It deliberately uses raw sockets and hand-written CONNECT requests instead of the
application's transport, to show that refusals come from the network and the
proxy, not from application code that could be modified. Prints one JSON object.

Usage (from the host): docker compose exec -T worker python - [mode] < egress_probe.py
  mode "app" (default): run from an application container on em-internal.
  mode "outside":       run from a container on the egress network (not allowed to use the proxy).
"""

import json
import socket
import ssl
import sys

PROXY = ("egress-proxy", 3128)
TIMEOUT = 8.0
# The one real request (Europe PMC search) may take longer than a refusal.
HTTPS_TIMEOUT = 30.0


def direct_tcp(host: str, port: int) -> str:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT):
            return "connected"
    except OSError as error:
        return f"refused:{type(error).__name__}:{error.errno}"


def direct_dns(name: str) -> str:
    try:
        return "resolved:" + ",".join(sorted({str(a[4][0]) for a in socket.getaddrinfo(name, 443)}))
    except OSError as error:
        return f"unresolved:{type(error).__name__}"


def proxy_request(raw: str, proxy: tuple[str, int] = PROXY) -> str:
    try:
        with socket.create_connection(proxy, timeout=TIMEOUT) as stream:
            stream.sendall(raw.encode("ascii"))
            line = stream.recv(4096).split(b"\r\n", 1)[0].decode("latin-1")
            return "status:" + (line.split(" ")[1] if line.count(" ") >= 1 else "none")
    except OSError as error:
        return f"proxy_unreachable:{type(error).__name__}"


def connect(target: str, proxy: tuple[str, int] = PROXY) -> str:
    return proxy_request(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n", proxy)


def tunnel_https(host: str, path: str) -> str:
    """CONNECT through the proxy, verify the origin's certificate end to end, GET path."""
    try:
        raw = socket.create_connection(PROXY, timeout=HTTPS_TIMEOUT)
        raw.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
        reply = b""
        while b"\r\n\r\n" not in reply:
            chunk = raw.recv(4096)
            if not chunk:
                return "tunnel_closed"
            reply += chunk
        status = reply.split(b" ", 2)[1].decode()
        if status != "200":
            raw.close()
            return f"tunnel_status:{status}"
        context = ssl.create_default_context()
        with context.wrap_socket(raw, server_hostname=host) as tls:
            tls.sendall(
                f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: EmailMonitor-egress-probe\r\n"
                "Accept: application/json\r\nConnection: close\r\n\r\n".encode()
            )
            head = tls.recv(4096).split(b"\r\n", 1)[0].decode("latin-1")
            return "https_status:" + head.split(" ")[1]
    except (OSError, ssl.SSLError) as error:
        return f"error:{type(error).__name__}"


def app_mode() -> dict[str, str]:
    ebi = "www.ebi.ac.uk"
    return {
        # 1. Direct internet without the proxy.
        "direct_tcp_public_ip": direct_tcp("1.1.1.1", 443),
        "direct_tcp_public_ip_80": direct_tcp("1.1.1.1", 80),
        "direct_dns_allowlisted_name": direct_dns(ebi),
        "direct_tcp_allowlisted_name": direct_tcp(ebi, 443),
        # 2. Allowlisted host through the proxy (one real Europe PMC request).
        "proxy_allowlisted_https": tunnel_https(
            ebi, "/europepmc/webservices/rest/search?query=malaria&format=json&pageSize=1"
        ),
        # 3. Non-allowlisted domains.
        "proxy_non_allowlisted": connect("example.com:443"),
        "proxy_allowlisted_suffix_trick": connect("www.ebi.ac.uk.attacker.example:443"),
        "proxy_allowlisted_subdomain": connect("evil.www.ebi.ac.uk:443"),
        # 4. IP literals.
        "proxy_ip_literal_public": connect("1.1.1.1:443"),
        "proxy_ip_literal_private": connect("10.0.0.1:443"),
        "proxy_ip_literal_loopback": connect("127.0.0.1:443"),
        "proxy_ip_literal_metadata": connect("169.254.169.254:443"),
        "proxy_ip_literal_v6": connect("[2606:4700:4700::1111]:443"),
        "proxy_ip_literal_v6_loopback": connect("[::1]:443"),
        # 5. Allowlisted names that resolve to blocked addresses (resolved by the proxy).
        "proxy_name_to_private": connect("private-probe.test:443"),
        "proxy_name_to_loopback": connect("loopback-probe.test:443"),
        "proxy_name_to_link_local": connect("linklocal-probe.test:443"),
        "proxy_name_to_metadata": connect("metadata-probe.test:443"),
        "proxy_name_to_cgnat": connect("cgnat-probe.test:443"),
        "proxy_name_to_ula_v6": connect("ula-probe.test:443"),
        "proxy_name_to_unspecified_v6": connect("unspecified-probe.test:443"),
        "proxy_name_to_teredo_v6": connect("teredo-probe.test:443"),
        "proxy_name_to_6to4_v6": connect("sixtofour-probe.test:443"),
        "proxy_name_to_public_v6_control": connect("public-v6-control.test:443"),
        # Control: an allowlisted name with a public address is tunnelled, so the
        # refusals above come from the post-resolution address rule (R5).
        "proxy_name_to_public_control": connect("public-control.test:443"),
        # 6. Ports other than 443 and plain HTTP.
        "proxy_port_80": connect(f"{ebi}:80"),
        "proxy_port_8443": connect(f"{ebi}:8443"),
        "proxy_port_22": connect(f"{ebi}:22"),
        # 7. Port 993 (IMAP over TLS, document 108): only for mail-allowlist names.
        #    An HTTPS-allowlisted host and an unlisted mail host are both refused.
        "proxy_port_993_https_host": connect(f"{ebi}:993"),
        "proxy_port_993_unlisted": connect("imap.gmail.com:993"),
        "proxy_plain_http_get": proxy_request(
            f"GET http://{ebi}/europepmc/webservices/rest/search"
            "?query=x&api_key=SECRETPROBE HTTP/1.1\r\n"
            f"Host: {ebi}\r\n\r\n"
        ),
    }


def outside_mode(proxy_address: str) -> dict[str, str]:
    return {
        "outside_connect_allowlisted": connect("www.ebi.ac.uk:443", (proxy_address, 3128)),
    }


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "app"
    result = app_mode() if mode == "app" else outside_mode(sys.argv[2])
    print(json.dumps(result, sort_keys=True))
