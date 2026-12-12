"""WP-1.5c: generic OIDC issuer adapter (D8), production API model and Foundation gate.

Synthetic issuer only (locally generated RSA keys, fake HTTP port or a local TLS
proxy); no network, no real client secret.
"""

from __future__ import annotations

import json
import ssl
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from emailmonitor.config import Settings
from emailmonitor.fetching.egress import EgressProxy
from emailmonitor.identity.egress_http import IdentityEgress
from emailmonitor.identity.foundation import Foundation
from emailmonitor.identity.issuer import (
    ConfidentialExchange,
    HttpReply,
    IssuerDenied,
    JwksKeys,
    discover,
)
from emailmonitor.identity.oidc import AuthenticationDenied, OIDCProvider
from emailmonitor.runtime.production_api import ProductionAPI
from jwt.algorithms import RSAAlgorithm
from pydantic import ValidationError
from test_egress_transport import FakeProxy, Pki, http, pki  # noqa: F401 - fixture

ISSUER = "https://issuer.example.test"
HOSTS = frozenset({"issuer.example.test", "keys.example.test"})
CLIENT = "owner-client.apps.example.test"
SECRET = "synthetic-client-secret-not-real"
REDIRECT = "https://localhost:8443/auth/complete"
AUTH_ENDPOINT = ISSUER + "/o/oauth2/v2/auth"
TOKEN_ENDPOINT = ISSUER + "/token"
JWKS_URI = "https://keys.example.test/oauth2/v3/certs"
DISCOVERY: dict[str, object] = {
    "issuer": ISSUER,
    "authorization_endpoint": AUTH_ENDPOINT,
    "token_endpoint": TOKEN_ENDPOINT,
    "jwks_uri": JWKS_URI,
    "id_token_signing_alg_values_supported": ["RS256"],
}


def keypair() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key: rsa.RSAPrivateKey, kid: str, **extra: object) -> dict[str, object]:
    value: dict[str, object] = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    value.update({"kid": kid, "use": "sig", "alg": "RS256", **extra})
    return value


def reply(document: object, status: int = 200, media: str = "application/json") -> HttpReply:
    return HttpReply(status, media, json.dumps(document).encode())


@dataclass
class FakeIssuerHttp:
    """Synthetic issuer behind the IdentityHttp port; records every request."""

    replies: dict[tuple[str, str], list[HttpReply]] = field(default_factory=dict)
    calls: list[tuple[str, str, dict[str, str] | None]] = field(default_factory=list)

    def add(self, method: str, url: str, *replies: HttpReply) -> None:
        self.replies.setdefault((method, url), []).extend(replies)

    def request(
        self,
        method: Literal["GET", "POST"],
        url: str,
        *,
        form: Mapping[str, str] | None = None,
        max_bytes: int = 65_536,
    ) -> HttpReply:
        self.calls.append((method, url, dict(form) if form is not None else None))
        queue = self.replies.get((method, url))
        if not queue:
            return HttpReply(404, "text/plain", b"")
        return queue.pop(0) if len(queue) > 1 else queue[0]


def issuer_http(*keys: dict[str, object]) -> FakeIssuerHttp:
    fake = FakeIssuerHttp()
    fake.add("GET", ISSUER + "/.well-known/openid-configuration", reply(DISCOVERY))
    fake.add("GET", JWKS_URI, reply({"keys": list(keys)}))
    return fake


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


# ---------------------------------------------------------------- discovery


def test_discovery_pins_the_issuer_and_its_endpoints() -> None:
    endpoints = discover(issuer_http(), ISSUER, HOSTS)
    assert endpoints.token_endpoint == ISSUER + "/token"
    assert endpoints.jwks_uri == JWKS_URI


@pytest.mark.parametrize(
    "change",
    [
        {"issuer": "https://other.example.test"},
        {"issuer": ISSUER + "/"},
        {"token_endpoint": "https://evil.example.test/token"},
        {"token_endpoint": "http://issuer.example.test/token"},
        {"token_endpoint": "https://issuer.example.test:8443/token"},
        {"token_endpoint": "https://user@issuer.example.test/token"},
        {"token_endpoint": "https://issuer.example.test/token?x=1"},
        {"jwks_uri": "https://169.254.169.254/latest"},
        {"authorization_endpoint": None},
        {"id_token_signing_alg_values_supported": ["HS256"]},
    ],
)
def test_discovery_refuses_untrusted_documents(change: dict[str, object]) -> None:
    document = {**DISCOVERY, **change}
    fake = FakeIssuerHttp()
    fake.add("GET", ISSUER + "/.well-known/openid-configuration", reply(document))
    with pytest.raises(IssuerDenied):
        discover(fake, ISSUER, HOSTS)


@pytest.mark.parametrize(
    "answer",
    [
        HttpReply(500, "application/json", b"{}"),
        HttpReply(200, "text/html", b"{}"),
        HttpReply(200, "application/json", b"[]"),
        HttpReply(200, "application/json", b"{" * 70_000),
        HttpReply(200, "application/json", b"\xff"),
    ],
)
def test_discovery_refuses_bad_replies(answer: HttpReply) -> None:
    fake = FakeIssuerHttp()
    fake.add("GET", ISSUER + "/.well-known/openid-configuration", answer)
    with pytest.raises(IssuerDenied):
        discover(fake, ISSUER, HOSTS)


def test_issuer_must_be_on_an_identity_host() -> None:
    with pytest.raises(IssuerDenied):
        discover(issuer_http(), "https://elsewhere.example.test", HOSTS)


# --------------------------------------------------------------------- keys


def test_keys_are_loaded_and_rotation_refresh_is_rate_limited() -> None:
    first, second = keypair(), keypair()
    fake = issuer_http(jwk(first, "k1"))
    clock = Clock()
    keys = JwksKeys(fake, JWKS_URI, clock=clock)
    keys.refresh()
    assert list(keys) == ["k1"] and "PUBLIC KEY" in keys["k1"]
    fake.replies[("GET", JWKS_URI)] = [reply({"keys": [jwk(second, "k2")]})]
    with pytest.raises(KeyError):
        keys["k2"]  # unknown key within a minute of the last fetch: no request
    assert sum(1 for c in fake.calls if c[1] == JWKS_URI) == 1
    clock.t += 61
    assert "PUBLIC KEY" in keys["k2"]  # rotation picked up with one refresh
    assert sum(1 for c in fake.calls if c[1] == JWKS_URI) == 2
    clock.t += 3600
    keys["k2"]  # stale after an hour: refreshed even for a known key
    assert sum(1 for c in fake.calls if c[1] == JWKS_URI) == 3


@pytest.mark.parametrize(
    "keys",
    [
        [],
        ["not-an-object"],
        [{"kty": "RSA", "n": "x", "e": "AQAB"}],  # no kid
        [{"kty": "EC", "kid": "only-ec", "crv": "P-256", "x": "x", "y": "y"}],
        "many",
        "small",
        "duplicate",
    ],
)
def test_unusable_key_sets_are_refused(keys: object) -> None:
    key = keypair()
    if keys == "many":
        keys = [jwk(key, f"k{i}") for i in range(11)]
    elif keys == "small":
        small = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        keys = [jwk(small, "small")]
    elif keys == "duplicate":
        keys = [jwk(key, "k"), jwk(key, "k")]
    fake = FakeIssuerHttp()
    fake.add("GET", JWKS_URI, reply({"keys": keys}))
    with pytest.raises(IssuerDenied):
        JwksKeys(fake, JWKS_URI).refresh()


def test_encryption_and_other_algorithm_keys_are_skipped() -> None:
    key = keypair()
    fake = FakeIssuerHttp()
    fake.add(
        "GET",
        JWKS_URI,
        reply({"keys": [jwk(key, "enc", use="enc"), jwk(key, "ps", alg="PS256"), jwk(key, "s")]}),
    )
    keys = JwksKeys(fake, JWKS_URI)
    keys.refresh()
    assert list(keys) == ["s"]


# ----------------------------------------------------------------- exchange


def exchange(fake: FakeIssuerHttp) -> ConfidentialExchange:
    return ConfidentialExchange(fake, TOKEN_ENDPOINT, CLIENT, SECRET, REDIRECT)


def test_exchange_posts_code_verifier_and_secret_and_reads_only_the_id_token() -> None:
    fake = FakeIssuerHttp()
    fake.add(
        "POST",
        TOKEN_ENDPOINT,
        reply({"id_token": "header.payload.sig", "access_token": "a", "refresh_token": "r"}),
    )
    assert exchange(fake).exchange("code-1", "verifier-1", REDIRECT) == "header.payload.sig"
    method, url, form = fake.calls[0]
    assert (method, url) == ("POST", TOKEN_ENDPOINT)
    assert form == {
        "grant_type": "authorization_code",
        "code": "code-1",
        "code_verifier": "verifier-1",
        "redirect_uri": REDIRECT,
        "client_id": CLIENT,
        "client_secret": SECRET,
    }
    assert SECRET not in repr(exchange(fake))


@pytest.mark.parametrize(
    "answer",
    [
        HttpReply(400, "application/json", b'{"error":"invalid_grant"}'),
        HttpReply(200, "text/html", b"{}"),
        reply({"access_token": "only"}),
        reply({"id_token": 7}),
        reply({"id_token": "x" * 40_000}),
    ],
)
def test_exchange_failures_are_fixed_and_carry_no_secret(answer: HttpReply) -> None:
    fake = FakeIssuerHttp()
    fake.add("POST", TOKEN_ENDPOINT, answer)
    with pytest.raises(AuthenticationDenied) as caught:
        exchange(fake).exchange("code", "verifier", REDIRECT)
    assert str(caught.value) == "" and caught.value.__cause__ is None
    assert SECRET not in repr(caught.value.__context__)


def test_exchange_refuses_another_redirect_without_a_request() -> None:
    fake = FakeIssuerHttp()
    with pytest.raises(AuthenticationDenied):
        exchange(fake).exchange("code", "verifier", "https://evil.example.test/auth/complete")
    with pytest.raises(AuthenticationDenied):
        exchange(fake).exchange("", "verifier", REDIRECT)
    assert fake.calls == []


# --------------------------------------------------- end to end (provider)


def provider(fake: FakeIssuerHttp, clock: Clock | None = None) -> OIDCProvider:
    endpoints = discover(fake, ISSUER, HOSTS)
    keys = JwksKeys(fake, endpoints.jwks_uri, clock=clock or Clock())
    keys.refresh()
    return OIDCProvider(
        issuer=endpoints.issuer,
        client_id=CLIENT,
        authorization_endpoint=endpoints.authorization_endpoint,
        redirect_uri=REDIRECT,
        verification_keys=keys,
        exchange_adapter=ConfidentialExchange(
            fake, endpoints.token_endpoint, CLIENT, SECRET, REDIRECT
        ),
        test_only=False,
    )


def id_token(key: rsa.RSAPrivateKey, kid: str, nonce: str, /, **claims: object) -> str:
    now = int(time.time())
    body: dict[str, object] = {
        "iss": ISSUER,
        "aud": CLIENT,
        "sub": "109876543210",
        "iat": now,
        "exp": now + 300,
        "nonce": nonce,
    }
    body.update(claims)
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": kid})


def with_token(fake: FakeIssuerHttp, token: str) -> None:
    fake.replies[("POST", TOKEN_ENDPOINT)] = [reply({"id_token": token})]


def test_verified_sign_in_returns_issuer_and_subject() -> None:
    key = keypair()
    fake = issuer_http(jwk(key, "k1"))
    oidc = provider(fake)
    with_token(fake, id_token(key, "k1", "n-1"))
    assert oidc.verify_code("code", "verifier", "n-1") == (ISSUER, "109876543210")
    url = oidc.authorization_url("state", "n-1", "verifier")
    assert url.startswith(AUTH_ENDPOINT + "?")
    assert "code_challenge_method=S256" in url and SECRET not in url


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://other.example.test"},
        {"aud": "another-client"},
        {"nonce": "other"},
        {"exp": int(time.time()) - 600},
        {"sub": ""},
        {"aud": [CLIENT, "other"], "azp": "other"},
    ],
)
def test_untrusted_tokens_are_refused(claims: dict[str, object]) -> None:
    key = keypair()
    fake = issuer_http(jwk(key, "k1"))
    oidc = provider(fake)
    with_token(fake, id_token(key, "k1", "n-1", **claims))
    with pytest.raises(AuthenticationDenied):
        oidc.verify_code("code", "verifier", "n-1")


def test_token_signed_by_a_key_the_issuer_does_not_publish_is_refused() -> None:
    published, other = keypair(), keypair()
    fake = issuer_http(jwk(published, "k1"))
    oidc = provider(fake)
    with_token(fake, id_token(other, "k1", "n-1"))
    with pytest.raises(AuthenticationDenied):
        oidc.verify_code("code", "verifier", "n-1")
    with_token(fake, id_token(other, "unknown-kid", "n-1"))
    with pytest.raises(AuthenticationDenied):
        oidc.verify_code("code", "verifier", "n-1")


# -------------------------------------------------- transport (egress proxy)


def test_identity_requests_go_through_the_proxy_with_verified_tls(
    pki: Pki,  # noqa: F811 - fixture
) -> None:
    fake = FakeProxy(pki)
    try:
        body = json.dumps({"id_token": "t"}).encode()
        fake.response = http(
            "200 OK",
            {"Content-Type": "application/json", "Content-Length": str(len(body))},
            body,
        )
        egress = IdentityEgress(
            proxy=EgressProxy("127.0.0.1", fake.port),
            allowed_hosts=frozenset({"www.ebi.ac.uk"}),
            tls_context=ssl.create_default_context(cafile=str(pki.ca_file)),
            reuse_connections=False,
        )
        answer = egress.request(
            "POST", "https://www.ebi.ac.uk/token", form={"client_secret": SECRET, "code": "c"}
        )
        assert (answer.status, answer.media_type, answer.body) == (200, "application/json", body)
        assert fake.connects == ["CONNECT www.ebi.ac.uk:443 HTTP/1.1"]
        sent = fake.requests[0]
        assert sent.startswith(b"POST /token HTTP/1.1\r\nHost: www.ebi.ac.uk\r\n")
        assert b"Content-Type: application/x-www-form-urlencoded" in sent
        with pytest.raises(IssuerDenied):
            egress.request("GET", "https://accounts.example.test/")  # not an approved host
        assert len(fake.connects) == 1
        fake.response = http("302 Found", {"Location": "https://x.example/", "Content-Length": "0"})
        with pytest.raises(IssuerDenied, match="identity_redirect_refused"):
            egress.request("GET", "https://www.ebi.ac.uk/.well-known/openid-configuration")
        with pytest.raises(IssuerDenied):
            egress.request("POST", "https://www.ebi.ac.uk/token")  # POST needs a form
    finally:
        fake.close()


# ------------------------------------------------------------- API config

ORG = UUID("6d1f2a8e-7c3b-4e59-9a10-2b4c6d8e0f12")


def api_document(**changes: object) -> dict[str, Any]:
    body: dict[str, Any] = {
        "environment": "production",
        "profile": "production-service",
        "runtime_database_url": "postgresql+pg8000://em_api:synthetic@postgres:5432/emailmonitor",
        "authentication_database_url": (
            "postgresql+pg8000://em_auth:synthetic@postgres:5432/emailmonitor"
        ),
        "internal_network_plaintext": True,
        "bindings": {
            "tenants": [
                {
                    "organization": str(ORG),
                    "worker": "3c5e7a9b-1d2f-4a6c-8e0b-2d4f6a8c0e1a",
                    "publisher": "4d6f8a0b-2e3f-4b7c-9e1b-3e5f7a9c1e2b",
                }
            ]
        },
        "identity": {
            "issuer": "https://accounts.google.com",
            "client_id": CLIENT,
            "client_secret": SECRET,
            "identity_hosts": [
                "accounts.google.com",
                "oauth2.googleapis.com",
                "www.googleapis.com",
            ],
        },
        "public_origin": "https://localhost:8443",
        "certificate": "/run/secrets/api.crt",
        "private_key": "/run/secrets/api.key",
        "egress_proxy": "http://egress-proxy:3128",
    }
    for key, value in changes.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return body


def api(body: dict[str, Any]) -> ProductionAPI:
    return ProductionAPI.model_validate_json(json.dumps(body))


def test_production_api_document() -> None:
    assert api(api_document()).unsubscribe_origin is None
    linked = api(api_document(unsubscribe_origin="https://unsubscribe.example.test"))
    assert linked.unsubscribe_origin == "https://unsubscribe.example.test"
    config = api(api_document())
    assert config.redirect_uri == REDIRECT
    assert config.settings().environment == "production"
    assert SECRET not in repr(config) and "synthetic@" not in repr(config)


IDENTITY = api_document()["identity"]


@pytest.mark.parametrize(
    "changes",
    [
        {"runtime_database_url": "postgresql+pg8000://em_api:s@127.0.0.1:5432/emailmonitor"},
        {"authentication_database_url": "postgresql+pg8000://em_api:s@postgres:5432/emailmonitor"},
        {"authentication_database_url": "postgresql+pg8000://em_auth:s@postgres:5432/other"},
        {"public_origin": "http://localhost:8443"},
        {"public_origin": "https://localhost:8443/app"},
        {"unsubscribe_origin": "http://unsubscribe.example.test"},
        {"unsubscribe_origin": "https://unsubscribe.example.test/u"},
        {"public_origin": "https://127.0.0.1:8443"},
        {"public_origin": "https://user@localhost:8443"},
        {"egress_proxy": "http://evil-proxy:3128"},
        {"bindings": {"tenants": []}},
        {"identity_stub": True},
        {"fixture_mode": True},
        {"listen_port": 80},
        {"identity": {**IDENTITY, "issuer": "https://evil.example.test"}},
        {"identity": {**IDENTITY, "issuer": "http://accounts.google.com"}},
        {"identity": {**IDENTITY, "issuer": "https://accounts.google.com/x"}},
        {"identity": {**IDENTITY, "identity_hosts": ["127.0.0.1"]}},
        {"identity": {**IDENTITY, "identity_hosts": ["localhost", "accounts.google.com"]}},
        {"identity": {**IDENTITY, "identity_hosts": [f"h{i}.example.test" for i in range(5)]}},
        {"identity": {**IDENTITY, "client_secret": "has space"}},
        {"identity": {**IDENTITY, "client_secret": ""}},
        {"identity": {**IDENTITY, "verification_keys": {}}},
        {"live_sources": ["europe-pmc"]},
        {"mail_reading": True},
        {"mailbox_master_key": "/tmp/key"},
        {"metrics_token": "/tmp/token"},
        {"metrics_token": "/run/secrets/mailbox_master_key"},
        {"decision_provider_key": "/tmp/openrouter"},
        {"decision_daily_cost_cap": 0},
        {"decision_daily_cost_cap": 100.5},
    ],
)
def test_production_api_refuses(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as caught:
        api(api_document(**changes))
    assert SECRET not in str(caught.value)


def test_decision_provider_is_offered_only_with_its_key_file(tmp_path: Path) -> None:
    from emailmonitor.monitor.decisions import JevProvider
    from emailmonitor.monitor.jev_transport import load_jev_key
    from emailmonitor.runtime import production_api as production

    base = Foundation(database=object(), provider=object(), authentication=object())  # type: ignore[arg-type]
    off = production.decision_parts(base, api(api_document()))
    assert off.decision_providers is None and off.decision_daily_cost_cap == 1.0
    key_file = tmp_path / "openrouter_api_key"
    key_file.write_text("sk-or-synthetic-0123456789\n", encoding="ascii")
    assert str(load_jev_key(key_file)) == "JevKey(****)"
    for bad in ("short", "has space in it", ""):
        key_file.write_text(bad, encoding="ascii")
        with pytest.raises(ValueError, match="Decision provider key"):
            load_jev_key(key_file)
    with pytest.raises(ValueError, match="key file required"):
        load_jev_key(tmp_path / "missing")
    key_file.write_text("sk-or-synthetic-0123456789", encoding="ascii")
    on = api(
        api_document(
            decision_provider_key="/run/secrets/openrouter_api_key", decision_daily_cost_cap=2.5
        )
    )
    loaded: list[Path] = []

    def load(path: Path) -> object:
        loaded.append(path)
        return load_jev_key(key_file)

    offered = production.decision_parts(base, on, load)
    assert loaded == [Path("/run/secrets/openrouter_api_key")]
    assert offered.decision_daily_cost_cap == 2.5
    assert offered.decision_providers is not None
    provider = offered.decision_providers(ORG)
    assert isinstance(provider, JevProvider)
    assert offered.decision_providers(UUID(int=7)) is provider
    assert "sk-or-synthetic" not in repr(offered)


def test_metrics_are_off_unless_the_token_file_is_named() -> None:
    assert api(api_document()).metrics_token is None
    named = api(api_document(metrics_token="/run/secrets/metrics_token"))
    assert named.metrics_token == "/run/secrets/metrics_token"


def test_mail_reading_is_off_unless_the_key_and_the_switch_are_both_set(tmp_path: Path) -> None:
    import dataclasses

    from emailmonitor.monitor.imap_reader import IMAPReader
    from emailmonitor.runtime.production_api import load_mailbox_key, mail_parts

    base = Foundation(database=object(), provider=object(), authentication=object())  # type: ignore[arg-type]
    off = api(api_document())
    assert (off.mailbox_master_key, off.mail_reading) == (None, False)
    assert mail_parts(base, off) is base

    key_file = tmp_path / "mailbox_master_key"
    key_file.write_text("ab" * 32 + "\n", encoding="ascii")
    assert load_mailbox_key(key_file) == bytes([0xAB]) * 32
    for bad in ("ab" * 31, "zz" * 32, ""):
        key_file.write_text(bad, encoding="ascii")
        with pytest.raises(ValueError, match="Mailbox key"):
            load_mailbox_key(key_file)
    with pytest.raises(ValueError, match="Mailbox key file required"):
        load_mailbox_key(tmp_path / "missing")

    key_only = api(api_document(mailbox_master_key="/run/secrets/mailbox_master_key"))
    reading = api(
        api_document(mailbox_master_key="/run/secrets/mailbox_master_key", mail_reading=True)
    )
    key_file.write_text("ab" * 32, encoding="ascii")
    loaded: list[Path] = []

    def fake_key(path: Path) -> bytes:
        loaded.append(path)
        return load_mailbox_key(key_file)

    import emailmonitor.runtime.production_api as production

    production_load = production.load_mailbox_key
    production.load_mailbox_key = fake_key
    try:
        stored = mail_parts(base, key_only)
        assert stored.mailbox_secrets is not None
        assert stored.mail_reader is None and stored.mailbox_login is None
        live = mail_parts(base, reading)
        assert isinstance(live.mail_reader, IMAPReader) and live.mail_reader.resolve is None
        assert live.mailbox_login is not None
        assert dataclasses.replace(live, mail_reader=None).mail_reader is None
    finally:
        production.load_mailbox_key = production_load
    assert loaded == [Path("/run/secrets/mailbox_master_key")] * 2


# ------------------------------------------------------- Foundation gate


def foundation(oidc: OIDCProvider) -> Foundation:
    return Foundation(database=object(), provider=oidc, authentication=object())  # type: ignore[arg-type]


def test_foundation_gate_ties_production_to_the_reviewed_adapter() -> None:
    key = keypair()
    production = provider(issuer_http(jwk(key, "k1")))
    production_settings = Settings(environment="production")
    assert foundation(production).router(production_settings).prefix == "/api/v1"
    test_settings = Settings(environment="test", fixture_mode=True, identity_stub=True)
    with pytest.raises(ValueError):
        foundation(production).router(test_settings)

    class OtherExchange:
        def exchange(self, code: str, verifier: str, redirect_uri: str) -> str:
            return ""

    for test_only, adapter in ((True, production.exchange_adapter), (False, OtherExchange())):
        other = OIDCProvider(
            production.issuer,
            CLIENT,
            production.authorization_endpoint,
            REDIRECT,
            {"k1": "pem"},
            adapter,
            test_only=test_only,
        )
        with pytest.raises(ValueError):
            foundation(other).router(production_settings)


def test_test_profile_gate_is_unchanged() -> None:
    test_provider = OIDCProvider(
        ISSUER,
        CLIENT,
        ISSUER + "/authorize",
        REDIRECT,
        {"k": "pem"},
        object(),  # type: ignore[arg-type]
    )
    settings = Settings(environment="test", fixture_mode=True, identity_stub=True)
    assert foundation(test_provider).router(settings).prefix == "/api/v1"
    with pytest.raises(ValueError):
        foundation(test_provider).router(Settings(environment="production"))
    with pytest.raises(ValueError):
        foundation(test_provider).router(Settings(environment="test", fixture_mode=True))


# ------------------------------------------- callback for an unregistered account


class _Rows:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row

    def mappings(self) -> _Rows:
        return self

    def first(self) -> dict[str, object] | None:
        return self.row


class _Connection:
    def __init__(self, owner: _AuthenticationFake) -> None:
        self.owner = owner

    def execute(self, statement: object, parameters: dict[str, object]) -> _Rows:
        from sqlalchemy.exc import InternalError

        sql = str(statement)
        self.owner.statements.append(sql)
        if "consume_login_flow" in sql:
            return _Rows({"nonce": "n-1", "verifier": "verifier-1"})
        if "establish_session" in sql:
            if self.owner.failure is not None:
                raise self.owner.failure
            if not self.owner.registered:
                # The pg8000 shape of establish_session's RAISE EXCEPTION.
                detail = {"S": "ERROR", "C": "P0001", "M": "IDENTITY_UNAVAILABLE"}
                raise InternalError("SELECT 1", {}, Exception(detail))
            return _Rows(None)
        return _Rows(None)


class _AuthenticationFake:
    def __init__(self, registered: bool, failure: Exception | None = None) -> None:
        self.registered = registered
        self.failure = failure
        self.statements: list[str] = []

    @contextmanager
    def transaction(self) -> Iterator[_Connection]:
        yield _Connection(self)


def callback(
    registered: bool, token_claims: dict[str, object], failure: Exception | None = None
) -> tuple[int, dict[str, Any]]:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    key = keypair()
    fake = issuer_http(jwk(key, "k1"))
    oidc = provider(fake)
    with_token(fake, id_token(key, "k1", "n-1", **token_claims))
    authentication = _AuthenticationFake(registered, failure)
    gate = Foundation(
        database=object(),  # type: ignore[arg-type]
        provider=oidc,
        authentication=authentication,  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(gate.router(Settings(environment="production")))
    with TestClient(app, base_url="https://localhost:8443") as client:
        client.cookies.set("__Host-emailmonitor_login", "state-1")
        response = client.get("/api/v1/auth/callback", params={"state": "state-1", "code": "c"})
    return response.status_code, response.json()


def test_unregistered_account_sees_only_its_own_subject_and_gets_no_session() -> None:
    status, body = callback(registered=False, token_claims={})
    assert status == 403
    assert body == {
        "detail": "Sign-in verified, but this account is not registered",
        "issuer": ISSUER,
        "subject": "109876543210",
    }


@pytest.mark.parametrize("failure", ["connection", "other_raise", "string_message"])
def test_other_database_errors_are_server_errors_that_name_nobody(failure: str) -> None:
    from sqlalchemy.exc import InternalError, OperationalError

    error: Exception = {
        "connection": OperationalError("SELECT 1", {}, Exception("connection refused")),
        "other_raise": InternalError(
            "SELECT 1", {}, Exception({"S": "ERROR", "C": "P0001", "M": "SESSION_LIMIT"})
        ),
        # The message text alone is not enough: it must be the structured P0001 error.
        "string_message": InternalError("SELECT 1", {}, Exception("IDENTITY_UNAVAILABLE")),
    }[failure]
    status, body = callback(registered=False, token_claims={}, failure=error)
    assert status == 503
    assert body == {"detail": "Sign-in is temporarily unavailable"}
    assert ISSUER not in json.dumps(body) and "109876543210" not in json.dumps(body)


def test_registered_account_gets_a_session() -> None:
    status, body = callback(registered=True, token_claims={})
    assert status == 200 and body["authenticated"] is True


def test_unverified_sign_in_discloses_nothing() -> None:
    status, body = callback(registered=False, token_claims={"aud": "another-client"})
    assert status == 401 and body == {"detail": "Authentication failed"}
