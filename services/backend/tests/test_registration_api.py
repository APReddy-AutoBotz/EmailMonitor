"""First sign-in on a new installation shows only the account's own id (document 118).

A synthetic issuer with local keys. The flow test needs the disposable PostgreSQL and is
skipped without it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from emailmonitor.organizations.database import AuthenticationDatabase
from emailmonitor.runtime import provision
from emailmonitor.runtime.production_api import ProductionAPI, production_service_api
from emailmonitor.runtime.registration_api import _application, registration_api
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from test_production_identity import (
    SECRET,
    api,
    api_document,
    id_token,
    issuer_http,
    jwk,
    keypair,
    provider,
    with_token,
)
from test_provision_api import IDENTITY, Engine, rows, run, secrets

EMPTY: dict[str, Any] = {"bindings": {"tenants": []}, "registration_only": True}


def test_registration_serves_no_tenant_and_the_normal_api_needs_one() -> None:
    config = api(api_document(**EMPTY))
    assert config.registration_only and not config.bindings.tenants
    assert not api(api_document()).registration_only
    key = "/run/secrets/mailbox_master_key"
    refused: list[dict[str, Any]] = [
        {"bindings": {"tenants": []}},
        {"registration_only": True},
        {**EMPTY, "scheduler": True},
        {**EMPTY, "mail_reading": True, "mailbox_master_key": key},
        {**EMPTY, "live_sources": ["europe-pmc"], "live_approval_reference": "synthetic"},
    ]
    for bad in refused:
        with pytest.raises(ValidationError):
            api(api_document(**bad))
    oidc = provider(issuer_http(jwk(keypair(), "k1")))
    with pytest.raises(ValueError, match="Tenant"), production_service_api(config, oidc):
        pass
    normal = api(api_document())
    with pytest.raises(ValueError, match="Registration"), registration_api(normal, oidc):
        pass


@pytest.fixture
def authentication() -> Iterator[AuthenticationDatabase]:
    url = os.environ.get("EM_TEST_AUTH_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    database = AuthenticationDatabase(url)
    yield database
    database.engine.dispose()


def test_the_account_sees_its_own_id_once_and_gets_no_session(
    authentication: AuthenticationDatabase,
) -> None:
    key = keypair()
    fake = issuer_http(jwk(key, "k1"))
    admin = create_engine(os.environ["EM_TEST_ADMIN_DATABASE_URL"])
    count = text("SELECT count(*) FROM emailmonitor.sessions")
    with admin.connect() as c:
        before: int = c.execute(count).scalar_one()
    app = _application(authentication, provider(fake))
    with TestClient(app, base_url="https://localhost:8443", follow_redirects=False) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        home = client.get("/")
        assert "nobody access" in home.text and "script" not in home.text
        assert "default-src 'none'" in home.headers["content-security-policy"]

        def begin() -> dict[str, str]:
            sent = client.get("/api/v1/auth/start")
            assert sent.status_code == 303
            query = parse_qs(urlsplit(sent.headers["location"]).query)
            # The issuer returns whatever it was given: markup must stay text.
            with_token(fake, id_token(key, "k1", query["nonce"][0], sub="<b>1098</b>"))
            return {"state": query["state"][0], "code": "synthetic"}

        answer = begin()
        assert client.get("/auth/complete", params={**answer, "state": "x"}).status_code == 401
        shown = client.get("/auth/complete", params=answer)
        assert shown.status_code == 200
        assert "&lt;b&gt;1098&lt;/b&gt;" in shown.text and "<b>" not in shown.text
        assert shown.headers["cache-control"] == "no-store"
        # Used once, and without the starting browser's cookie it shows nothing.
        client.cookies.set("__Host-emailmonitor_login", answer["state"])
        assert client.get("/auth/complete", params=answer).status_code == 401
        answer = begin()
        client.cookies.clear()
        other = client.get("/auth/complete", params=answer)
        assert other.status_code == 401 and "1098" not in other.text

        # A token for another application is refused.
        answer = begin()
        with_token(fake, id_token(key, "k1", "other-nonce"))
        assert client.get("/auth/complete", params=answer).status_code == 401

        # Nothing else exists here.
        for path in ("/api/v1/auth/session", "/api/v1/auth/callback", "/docs", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert "emailmonitor_session" not in str(client.cookies)
    with admin.connect() as c:
        assert c.execute(count).scalar_one() == before
    admin.dispose()


class _Installation:
    """Answers whether any organization exists, as PostgreSQL would."""

    def __init__(self, exists: bool) -> None:
        self.exists = exists

    @contextmanager
    def begin(self) -> Iterator[_Installation]:
        yield self

    def execute(self, statement: object) -> _Installation:
        assert "FROM emailmonitor.organizations" in str(statement)
        return self

    def scalar_one(self) -> bool:
        return self.exists


def test_setup_writes_registration_once_then_the_normal_configuration(tmp_path: Path) -> None:
    out = secrets(tmp_path)
    new = _Installation(False)

    def register(engine: _Installation, identity: object | None = IDENTITY) -> dict[str, object]:
        return provision.provision_registration(
            engine, out, identity=identity, public_origin="https://app.example.test"
        )

    with pytest.raises(provision.Refused, match="identity_required"):
        register(new, None)
    with pytest.raises(provision.Refused, match="organization_exists"):
        register(_Installation(True))
    assert not (out / "api.json").exists()
    result = register(new)
    assert result == {"registration_only": True, "written": ["api.json"]}
    assert SECRET not in json.dumps(result)
    written = (out / "api.json").read_text("utf-8")
    assert ProductionAPI.model_validate_json(written).registration_only
    assert (out / "api.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(provision.Refused, match="exists_api.json"):
        register(new)

    # Once an organization exists, `provision api` leaves this mode and keeps the rest.
    run(Engine(rows(UUID(int=1))), out)
    after = ProductionAPI.model_validate_json((out / "api.json").read_text("utf-8"))
    assert not after.registration_only and len(after.bindings.tenants) == 1
    assert after.public_origin == "https://app.example.test"
    assert after.identity.client_secret == SECRET
