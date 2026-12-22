"""Static checks for the production Compose profile (WP-1.5e, document 96 section 3.5).

Parsed with Docker's own Compose parser, so anchors and merges resolve exactly as
deployed. The running boundary (no port publishing from an internal-only network,
relay reachability) was checked on the owner's PC; see document 95.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "deploy" / "compose"


def _config(tmp_path: Path) -> dict:  # type: ignore[type-arg]
    if shutil.which("docker") is None:
        pytest.skip("docker CLI unavailable")
    env = dict(
        os.environ,
        EM_POSTGRES_PASSWORD="static-check",
        EM_RABBITMQ_PASSWORD="static-check",
        EM_SECRETS_DIR=str(tmp_path),
    )
    done = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE / "compose.yaml"),
            "-f",
            str(COMPOSE / "compose.production.yaml"),
            "--profile",
            "production",
            "--profile",
            "production-provision",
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
        pytest.fail(f"docker compose config failed: {done.stderr[-400:]}")
    return json.loads(done.stdout)  # type: ignore[no-any-return]


def test_production_services_and_network_boundary(tmp_path: Path) -> None:
    config = _config(tmp_path)
    services = config["services"]
    production = {
        "migrate",
        "provision",
        "bootstrap",
        "api",
        "ingress",
        "worker-service",
        "publisher",
    }
    assert production <= set(services)
    assert {"egress-proxy", "postgres", "rabbitmq"} <= set(services)
    assert config["networks"]["em-internal"]["internal"] is True
    assert config["networks"]["em-ingress"].get("internal", False) is False
    for name in production:
        service = services[name]
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert "network_mode" not in service, name
        environment = service.get("environment") or {}
        assert set(environment) <= {"EM_EGRESS_PROXY"}, name
        if name == "ingress":
            assert set(service["networks"]) == {"em-internal", "em-ingress"}
            assert [(p["host_ip"], p["published"], p["target"]) for p in service["ports"]] == [
                ("127.0.0.1", "8443", 8443)
            ]
            assert not service.get("secrets")
        else:
            # Every other application container has no route but the proxy.
            assert set(service["networks"]) == {"em-internal"}, name
            assert not service.get("ports"), name
    # Nothing but the proxy and the ingress relay joins a non-internal network.
    for name, service in services.items():
        if name not in {"egress-proxy", "ingress"}:
            assert set(service.get("networks") or {}) <= {"em-internal"}, name


def test_commands_and_secrets(tmp_path: Path) -> None:
    config = _config(tmp_path)
    services = config["services"]
    assert services["api"]["command"] == ["api", "--config", "/run/secrets/api_config"]
    assert services["worker-service"]["command"] == [
        "worker",
        "--config",
        "/run/secrets/worker_config",
    ]
    assert services["publisher"]["command"] == [
        "publish-loop",
        "--config",
        "/run/secrets/publisher_config",
    ]
    assert services["worker-service"]["environment"] == {
        "EM_EGRESS_PROXY": "http://egress-proxy:3128"
    }
    assert services["ingress"]["entrypoint"] == ["python", "-m", "emailmonitor.runtime.tcp_relay"]
    for entry in config["secrets"].values():
        assert Path(entry["file"]).resolve().is_relative_to(tmp_path.resolve())
    assert {s["source"] for s in services["api"]["secrets"]} == {
        "api_config",
        "api_certificate",
        "api_private_key",
    }
    assert {s["source"] for s in services["worker-service"]["secrets"]} == {"worker_config"}
    assert {s["source"] for s in services["publisher"]["secrets"]} == {"publisher_config"}


def test_application_image_carries_the_built_web_app() -> None:
    dockerfile = (COMPOSE / "app.Dockerfile").read_text(encoding="utf-8")
    assert (
        "FROM --platform=linux/amd64 node@sha256:"
        "873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS web"
    ) in dockerfile
    assert "pnpm install --frozen-lockfile" in dockerfile
    assert "COPY --from=web /web/apps/web/dist ./static-web" in dockerfile
    assert dockerfile.rstrip().splitlines()[-1].startswith("CMD")
    assert "USER 65532:65532" in dockerfile
    ignore = (COMPOSE / "app.Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!apps/web" in ignore and "**/node_modules" in ignore


def test_versioned_image_and_api_health_check(tmp_path: Path) -> None:
    """WP-7.1: one image tag per release; ingress opens only once the API is healthy."""
    config = _config(tmp_path)
    services = config["services"]
    for name in ("api", "worker-service", "publisher", "parse-spool", "migrate"):
        assert services[name]["image"] == "emailmonitor-app:local", name
    assert services["api"]["build"]["args"] == {"EM_VERSION": "local"}
    assert services["api"]["healthcheck"]["test"] == [
        "CMD",
        "python",
        "-m",
        "emailmonitor.runtime.healthcheck",
        "api",
    ]
    assert services["ingress"]["depends_on"]["api"]["condition"] == "service_healthy"
    dockerfile = (COMPOSE / "app.Dockerfile").read_text(encoding="utf-8")
    assert 'org.opencontainers.image.version="${EM_VERSION}"' in dockerfile
    # The parser refuses every other EM_ variable, so the shared image may set no other.
    assert re.findall(r"^(?:ENV)?\s+(EM_[A-Z_]*)=", dockerfile, flags=re.M) == ["EM_VERSION"]
    assert not any(k.startswith("EM_") for k in services["parse-spool"].get("environment") or {})
