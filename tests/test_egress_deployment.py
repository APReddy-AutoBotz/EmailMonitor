"""Static checks for the Compose egress boundary (WP-1.1).

The enforcement itself is proven against running containers by
scripts/deploy/egress_acceptance.py; these tests keep the committed
configuration from drifting away from what that run proved.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "deploy" / "compose"
SQUID = (COMPOSE / "egress-proxy" / "squid.conf").read_text(encoding="utf-8")


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "generate_egress_allowlist", ROOT / "scripts" / "deploy" / "generate_egress_allowlist.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _compose() -> dict:  # type: ignore[type-arg]
    """Docker's own parser, so anchors/merges are resolved exactly as deployed."""
    if shutil.which("docker") is None:
        pytest.skip("docker CLI unavailable")
    env = dict(os.environ, EM_POSTGRES_PASSWORD="static-check", EM_RABBITMQ_PASSWORD="static-check")
    done = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE / "compose.yaml"),
            "--profile",
            "local",
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=False,
    )
    if done.returncode != 0:
        pytest.skip("docker compose unavailable: " + done.stderr[-200:])
    return json.loads(done.stdout)  # type: ignore[no-any-return]


def _hosts(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def test_allowlist_is_generated_from_approved_sources() -> None:
    generator = _generator()
    assert (COMPOSE / "egress-proxy" / "allowlist.txt").read_text(
        encoding="utf-8"
    ) == generator.generate()
    # Europe PMC and Crossref (approved sources; Crossref owner 2026-12-09), the
    # four D2 publisher hosts (owner, 2026-12-06), the decision provider (owner,
    # 2026-12-12, document 103) and Microsoft 365 sign-in and Graph (owner,
    # 2026-12-12, document 106) and Gmail's token, user-info and send hosts (owner
    # decision D5, 2026-12-12, document 101). PMC Cloud Service: owner-approved trial,
    # 2026-12-22, document 113. Google sign-in to the app: accounts.google.com and
    # www.googleapis.com (owner, 2026-12-23, document 119).
    assert _hosts(COMPOSE / "egress-proxy" / "allowlist.txt") == [
        "accounts.google.com",
        "api.crossref.org",
        "bg.copernicus.org",
        "gmail.googleapis.com",
        "graph.microsoft.com",
        "journals.plos.org",
        "login.microsoftonline.com",
        "oauth2.googleapis.com",
        "openidconnect.googleapis.com",
        "openrouter.ai",
        "pmc-oa-opendata.s3.amazonaws.com",
        "www.beilstein-journals.org",
        "www.ebi.ac.uk",
        "www.googleapis.com",
        "www.scielo.br",
    ]


@pytest.mark.parametrize(
    "value",
    ["10.0.0.1", "[::1]", "169.254.169.254", ".ebi.ac.uk", "WWW.EBI.AC.UK", "ebi", "a b.org"],
)
def test_allowlist_rejects_non_exact_hosts(value: str) -> None:
    with pytest.raises(ValueError):
        _generator().valid_host(value)


def test_mail_allowlist_is_generated_and_holds_only_approved_mail_hosts(tmp_path: Path) -> None:
    generator = _generator()
    committed = (COMPOSE / "egress-proxy" / "mail-allowlist.txt").read_text(encoding="utf-8")
    assert committed == generator.generate_mail()
    # No mailbox approved yet: only the placeholder that never resolves (RFC 6761).
    assert _hosts(COMPOSE / "egress-proxy" / "mail-allowlist.txt") == ["no-mail-host.invalid"]
    assert not set(_hosts(COMPOSE / "egress-proxy" / "mail-allowlist.txt")) & set(
        _hosts(COMPOSE / "egress-proxy" / "allowlist.txt")
    )
    (tmp_path / "approved-mail-hosts.txt").write_text(
        "# test\nimap.mail.example\n", encoding="utf-8"
    )
    assert generator.generate_mail(tmp_path).splitlines()[-1] == "imap.mail.example"
    (tmp_path / "approved-mail-hosts.txt").write_text("10.0.0.1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="IP literal"):
        generator.generate_mail(tmp_path)


def test_unknown_source_cannot_add_hosts(tmp_path: Path) -> None:
    (tmp_path / "approved-sources.json").write_text(
        '{"sources": [{"source": "openalex", "decision": "x"}]}', encoding="utf-8"
    )
    (tmp_path / "approved-publisher-hosts.txt").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown or unsupported"):
        _generator().generate(tmp_path)


def test_unknown_service_cannot_add_hosts_and_each_needs_a_decision(tmp_path: Path) -> None:
    generator = _generator()
    (tmp_path / "approved-sources.json").write_text('{"sources": []}', encoding="utf-8")
    (tmp_path / "approved-publisher-hosts.txt").write_text("", encoding="utf-8")
    (tmp_path / "approved-services.json").write_text(
        '{"services": [{"service": "openai", "decision": "x"}]}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Unknown outbound service"):
        generator.generate(tmp_path)
    (tmp_path / "approved-services.json").write_text(
        '{"services": [{"service": "decision-provider-jev", "decision": ""}]}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="without a decision"):
        generator.generate(tmp_path)
    (tmp_path / "approved-services.json").write_text('{"services": []}', encoding="utf-8")
    assert "openrouter.ai" not in generator.generate(tmp_path)


def test_test_allowlist_is_generated_list_plus_synthetic_names_only() -> None:
    extra = set(_hosts(COMPOSE / "egress-proxy" / "allowlist.egress-test.txt")) - set(
        _hosts(COMPOSE / "egress-proxy" / "allowlist.txt")
    )
    assert extra and all(name.endswith(".test") for name in extra)
    assert "allowlist.egress-test.txt" not in (COMPOSE / "compose.yaml").read_text(encoding="utf-8")


def test_squid_rules_deny_in_the_proven_order() -> None:
    rules = re.findall(r"^http_access .+$", SQUID, flags=re.M)
    assert rules == [
        "http_access deny !app_net",
        "http_access deny !CONNECT",
        "http_access deny !https_port !imaps_port",
        "http_access deny ip_literal_v4",
        "http_access deny ip_literal_v6",
        "http_access deny https_port !allowed_hosts",
        "http_access deny imaps_port !mail_hosts",
        "http_access deny blocked_dst",
        "http_access allow CONNECT https_port allowed_hosts",
        "http_access allow CONNECT imaps_port mail_hosts",
        "http_access deny all",
    ]
    assert re.search(r"^acl https_port port 443$", SQUID, flags=re.M)
    assert re.search(r"^acl imaps_port port 993$", SQUID, flags=re.M)
    assert re.search(
        r'^acl mail_hosts dstdomain -n "/etc/squid/em/mail-allowlist.txt"$', SQUID, flags=re.M
    )
    assert re.search(
        r'^acl allowed_hosts dstdomain -n "/etc/squid/em/allowlist.txt"$', SQUID, flags=re.M
    )
    blocked = " ".join(re.findall(r"^acl blocked_dst dst (.+)$", SQUID, flags=re.M)).split()
    for required in (
        "10.0.0.0/8",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "0.0.0.0/8",
        "::/128",
        "::1/128",
        "2001::/32",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
    ):
        assert required in blocked
    assert "%ru" not in SQUID and "cache deny all" in SQUID


def test_only_the_proxy_reaches_the_egress_network_and_nothing_publishes_ports() -> None:
    compose = _compose()
    assert compose["networks"]["em-internal"]["internal"] is True
    subnet = compose["networks"]["em-internal"]["ipam"]["config"][0]["subnet"]
    assert f"acl app_net src {subnet}" in SQUID
    for name, service in compose["services"].items():
        assert "ports" not in service, name
        names = sorted(service.get("networks") or {})
        if name == "egress-proxy":
            assert sorted(names) == ["em-egress", "em-internal"]
            assert service["user"] == "13:13" and service["cap_drop"] == ["ALL"]
            assert "cap_add" not in service
        elif name == "parser":
            assert service["network_mode"] == "none"
        else:
            assert names == ["em-internal"], name
            if name in ("worker",):
                assert service["read_only"] is True and service["cap_drop"] == ["ALL"]
    for name in ("egress-proxy", "postgres", "rabbitmq"):
        assert "@sha256:" in compose["services"][name]["image"], name
