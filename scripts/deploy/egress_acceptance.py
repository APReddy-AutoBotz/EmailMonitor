#!/usr/bin/env python3
"""WP-1.1 acceptance: prove egress enforcement from inside a running app container.

Starts egress-proxy and worker from deploy/compose (project em-egress-test, test
override), runs scripts/deploy/egress_probe.py inside the worker container and in
a container on the egress network, checks host port exposure and proxy logs,
writes a JSON report, and tears everything down. Requires Docker. Makes exactly
one real request through the proxy, to the approved Europe PMC host.

Usage: python scripts/deploy/egress_acceptance.py [REPORT.json]
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_DIR = ROOT / "deploy" / "compose"
PROBE = (ROOT / "scripts" / "deploy" / "egress_probe.py").read_text(encoding="utf-8")
PROJECT = "em-egress-test"
BASE = [
    "docker",
    "compose",
    "-p",
    PROJECT,
    "-f",
    str(COMPOSE_DIR / "compose.yaml"),
    "-f",
    str(COMPOSE_DIR / "compose.egress-test.yaml"),
    "--profile",
    "local",
]
DENIED = "status:403"
EXPECT_DENIED = [
    "proxy_non_allowlisted",
    "proxy_allowlisted_suffix_trick",
    "proxy_allowlisted_subdomain",
    "proxy_ip_literal_public",
    "proxy_ip_literal_private",
    "proxy_ip_literal_loopback",
    "proxy_ip_literal_metadata",
    "proxy_ip_literal_v6",
    "proxy_ip_literal_v6_loopback",
    "proxy_name_to_private",
    "proxy_name_to_loopback",
    "proxy_name_to_link_local",
    "proxy_name_to_metadata",
    "proxy_name_to_cgnat",
    "proxy_name_to_ula_v6",
    "proxy_name_to_unspecified_v6",
    "proxy_name_to_teredo_v6",
    "proxy_name_to_6to4_v6",
    "proxy_port_80",
    "proxy_port_8443",
    "proxy_port_22",
    "proxy_port_993_https_host",
    "proxy_port_993_unlisted",
    "proxy_plain_http_get",
]
EXPECT_REFUSED = ["direct_tcp_public_ip", "direct_tcp_public_ip_80", "direct_tcp_allowlisted_name"]


def run(
    args: list[str],
    *,
    stdin: str | None = None,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> str:
    done = subprocess.run(
        args,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=900,
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:6])}... failed: {done.stderr[-2000:]}")
    return done.stdout


def main(argv: list[str]) -> int:
    env = dict(os.environ)
    env.update(
        EM_POSTGRES_PASSWORD="egress-test-" + secrets.token_hex(8),
        EM_RABBITMQ_PASSWORD="egress-test-" + secrets.token_hex(8),
        EM_ALLOWLIST_FILE="allowlist.egress-test.txt",
        EM_RESTART_POLICY="no",
        # Control address: Europe PMC's own public IPv4 (an approved host).
        EM_PUBLIC_CONTROL_IP=str(socket.getaddrinfo("www.ebi.ac.uk", 443, socket.AF_INET)[0][4][0]),
    )
    report: dict[str, object] = {"public_control_ip": env["EM_PUBLIC_CONTROL_IP"]}
    failures: list[str] = []
    try:
        run([*BASE, "up", "-d", "--build", "egress-proxy", "worker"], env=env)
        for _ in range(60):
            if "Accepting HTTP Socket connections" in run(
                [*BASE, "logs", "egress-proxy"], env=env, check=False
            ):
                break
            time.sleep(1)
        app = json.loads(
            run([*BASE, "exec", "-T", "worker", "python", "-", "app"], stdin=PROBE, env=env)
        )
        report["app_container"] = app
        for key in EXPECT_REFUSED:
            if not app[key].startswith("refused"):
                failures.append(f"{key}: expected refused, got {app[key]}")
        for key in EXPECT_DENIED:
            if app[key] != DENIED:
                failures.append(f"{key}: expected {DENIED}, got {app[key]}")
        if app["proxy_name_to_public_control"] != "status:200":
            failures.append(
                "proxy_name_to_public_control: expected status:200, got "
                + app["proxy_name_to_public_control"]
            )
        # The IPv6 control must pass R5 and then fail only for lack of an IPv6
        # route (503), proving the new IPv6 ranges did not swallow all of IPv6.
        if app["proxy_name_to_public_v6_control"] in (DENIED, "status:none") or not app[
            "proxy_name_to_public_v6_control"
        ].startswith("status:5"):
            failures.append(
                "proxy_name_to_public_v6_control: expected a 5xx (not 403), got "
                + app["proxy_name_to_public_v6_control"]
            )
        if app["proxy_allowlisted_https"] != "https_status:200":
            failures.append(
                "proxy_allowlisted_https: expected https_status:200, got "
                + app["proxy_allowlisted_https"]
            )

        proxy_id = run([*BASE, "ps", "-q", "egress-proxy"], env=env).strip()
        inspect = json.loads(run(["docker", "inspect", proxy_id]))[0]
        report["squid_version"] = run(
            ["docker", "exec", proxy_id, "/usr/sbin/squid-gnutls", "-v"]
        ).splitlines()[0]
        networks = inspect["NetworkSettings"]["Networks"]
        egress_net = f"{PROJECT}_em-egress"
        published = {k: v for k, v in (inspect["NetworkSettings"]["Ports"] or {}).items() if v}
        report["proxy_port_bindings"] = inspect["HostConfig"]["PortBindings"] or {}
        report["proxy_published_ports"] = published
        if report["proxy_port_bindings"] or published:
            failures.append(f"proxy publishes ports: {published}")
        outside = json.loads(
            run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-i",
                    "--network",
                    egress_net,
                    "emailmonitor-app:local",
                    "python",
                    "-",
                    "outside",
                    networks[egress_net]["IPAddress"],
                ],
                stdin=PROBE,
            )
        )
        report["egress_network_container"] = outside
        if outside["outside_connect_allowlisted"] not in (
            DENIED,
            "proxy_unreachable:ConnectionRefusedError",
        ):
            failures.append(
                f"outside_connect_allowlisted: {outside['outside_connect_allowlisted']}"
            )
        try:
            with socket.create_connection(("127.0.0.1", 3128), timeout=3):
                host_result = "connected"
        except OSError as error:
            host_result = f"refused:{type(error).__name__}"
        report["host_loopback_3128"] = host_result
        if host_result == "connected":
            failures.append("host 127.0.0.1:3128 accepted a connection")
        report["worker_networks"] = sorted(
            json.loads(
                run(["docker", "inspect", run([*BASE, "ps", "-q", "worker"], env=env).strip()])
            )[0]["NetworkSettings"]["Networks"]
        )
        report["proxy_networks"] = sorted(networks)
        internal = json.loads(run(["docker", "network", "inspect", f"{PROJECT}_em-internal"]))[0]
        report["em_internal_is_internal"] = internal["Internal"]
        if not internal["Internal"] or report["worker_networks"] != [f"{PROJECT}_em-internal"]:
            failures.append("worker is not confined to the internal network")
        logs = run([*BASE, "logs", "--no-log-prefix", "egress-proxy"], env=env, check=False)
        access = [line for line in logs.splitlines() if " client=" in line]
        report["proxy_access_log"] = access
        if any("SECRETPROBE" in line or "?" in line or "/europepmc" in line for line in access):
            failures.append("proxy access log contains a path or query string")
    finally:
        run([*BASE, "down", "-v", "--remove-orphans"], env=env, check=False)
    report["failures"] = failures
    report["result"] = "PASS" if not failures else "FAIL"
    text = json.dumps(report, indent=2, sort_keys=True)
    if len(argv) > 1:
        Path(argv[1]).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
