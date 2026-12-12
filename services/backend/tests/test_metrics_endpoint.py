"""WP-7.1: health metrics for self-hosted installations (document 99)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from emailmonitor.runtime import provision
from emailmonitor.runtime.metrics import (
    CONTENT_TYPE,
    Metrics,
    authorized,
    install_metrics,
    load_metrics_token,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient

TOKEN = "t" * 40


def test_render_counts_by_method_and_status_class_only() -> None:
    now = [100.0]
    metrics = Metrics(version='1.2"x', clock=lambda: now[0])
    metrics.observe("GET", 200)
    metrics.observe("GET", 204)
    metrics.observe("POST", 403)
    metrics.observe("BREW", 999)
    now[0] = 142.4
    text = metrics.render(ready=False)
    assert 'emailmonitor_build_info{version="1.2\\"x"} 1' in text
    assert "emailmonitor_ready 0" in text
    assert "emailmonitor_uptime_seconds 42" in text
    assert 'emailmonitor_http_requests_total{method="GET",status="2xx"} 2' in text
    assert 'emailmonitor_http_requests_total{method="POST",status="4xx"} 1' in text
    assert 'emailmonitor_http_requests_total{method="OTHER",status="other"} 1' in text
    assert text.endswith("\n")


def app_with_metrics(ready: bool = True) -> tuple[TestClient, Metrics]:
    application = FastAPI()

    @application.get("/api/v1/organizations/{organization}/contacts")
    def contacts(organization: str) -> dict[str, str]:
        return {"organization": organization}

    metrics = install_metrics(application, TOKEN, lambda: ready)
    return TestClient(application), metrics


def test_metrics_need_the_bearer_token_and_look_like_an_unknown_path_without_it() -> None:
    client, _ = app_with_metrics()
    unknown = client.get("/nothing-here")
    for headers in ({}, {"Authorization": "Bearer " + "x" * 40}, {"Authorization": TOKEN}):
        refused = client.get("/metrics", headers=headers)
        assert refused.status_code == 404
        assert refused.json() == unknown.json()
        assert refused.headers["cache-control"] == "no-store"
        assert "emailmonitor_" not in refused.text


def test_metrics_never_record_paths_identities_or_tenants() -> None:
    client, _ = app_with_metrics(ready=False)
    organization = "11111111-2222-3333-4444-555555555555"
    assert (
        client.get(f"/api/v1/organizations/{organization}/contacts?q=ada@example.test").status_code
        == 200
    )
    client.get("/nothing-here")
    answer = client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 200
    assert answer.headers["content-type"] == CONTENT_TYPE
    assert answer.headers["cache-control"] == "no-store"
    assert "emailmonitor_ready 0" in answer.text
    assert 'emailmonitor_http_requests_total{method="GET",status="2xx"} 1' in answer.text
    assert 'emailmonitor_http_requests_total{method="GET",status="4xx"} 1' in answer.text
    for private in (organization, "contacts", "ada@example.test", TOKEN, "/api"):
        assert private not in answer.text


def test_authorized_compares_the_whole_bearer_token() -> None:
    assert authorized(f"Bearer {TOKEN}", TOKEN)
    for header in (None, "", TOKEN, f"bearer {TOKEN}", f"Bearer {TOKEN}x", f"Bearer {TOKEN[:-1]}"):
        assert not authorized(header, TOKEN)


def test_token_file_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "metrics_token"
    path.write_text(TOKEN + "\n", encoding="ascii")
    assert load_metrics_token(path) == TOKEN
    for bad in ("short", "a" * 129, "a b" * 20, "é" * 40, ""):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError, match="Metrics token"):
            load_metrics_token(path)
    link = tmp_path / "link"
    path.write_text(TOKEN, encoding="ascii")
    link.symlink_to(path)
    for refused in (link, tmp_path / "missing", tmp_path):
        with pytest.raises(ValueError, match="Metrics token file required"):
            load_metrics_token(refused)


def test_provision_creates_the_token_once_without_a_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert provision.main(["metrics-token", "--secrets", str(out)]) == 0
    token = load_metrics_token(out / "metrics_token")
    printed = capsys.readouterr().out
    assert json.loads(printed) == {"written": ["metrics_token"]} and token not in printed
    assert provision.main(["metrics-token", "--secrets", str(out)]) == 2
    assert load_metrics_token(out / "metrics_token") == token
