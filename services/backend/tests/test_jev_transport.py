"""Jev over the egress proxy (WP-5.2b): mock transport only, nothing leaves the process.

The JSON shapes follow the OpenRouter Decisions API as recorded in document 18; the
answers here are synthetic.
"""

from __future__ import annotations

import json
import ssl
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.monitor.decisions import FLAGS, JevProvider, ProviderAnswer, ProviderError, decide
from emailmonitor.monitor.jev_transport import (
    JEV_HOST,
    MAX_REPLY_BYTES,
    JevKey,
    jev_from_environment,
    jev_post,
    status_code,
)
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.sources.europepmc_live import TransportReply
from test_decisions_tenant import _client, _p, _ready_mailbox, answer
from test_egress_transport import HOST, FakeProxy, Pki, http
from test_egress_transport import pki as pki  # noqa: F401 - module fixture
from test_inbox_tenant import NOON, mail
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario

KEY = JevKey("sk-or-synthetic-test-key-0000")


def answer_body(bucket: str = "question", p: float = 0.96) -> bytes:
    answers: dict[str, object] = {
        "bucket": {
            "type": "choice",
            "choice": bucket,
            "probabilities": {bucket: p, "needs_person": round(1 - p, 3)},
        }
    }
    for name in FLAGS:
        answers[f"flag_{name}"] = {"type": "noul", "noul": 0.1}
    return json.dumps(
        {
            "model": "typesafe/jev-1.14",
            "answers": answers,
            "usage": {"input_tokens": 90, "cost": 0.00001},
        }
    ).encode()


@dataclass
class MockTransport:
    replies: list[TransportReply | FetchDenied]
    sent: list[tuple[SafeURL, bytes, str, int]] = field(default_factory=list)

    def post_json(
        self, url: SafeURL, body: bytes, authorization: str, max_bytes: int
    ) -> TransportReply:
        self.sent.append((url, body, authorization, max_bytes))
        reply = self.replies.pop(0)
        if isinstance(reply, FetchDenied):
            raise reply
        return reply


def ok(body: bytes) -> TransportReply:
    return TransportReply(status_code=200, media_type="application/json", body=body, elapsed_ms=5)


def status(code: int, retry_after: float | None = None) -> TransportReply:
    return TransportReply(
        status_code=code,
        media_type="application/json",
        body=b'{"error":"key sk-or-x"}',
        elapsed_ms=5,
        retry_after_seconds=retry_after,
    )


def test_one_typed_request_to_the_fixed_endpoint_with_the_key() -> None:
    mock = MockTransport([ok(answer_body())])
    provider = JevProvider(post=jev_post(mock, KEY, sleep=lambda s: None))
    result = provider.decide("Re: Your article", "Which issue is this for?")
    assert result.bucket == "question" and result.cost == 0.00001
    ((url, body, authorization, limit),) = mock.sent
    assert url.normalized == "https://openrouter.ai/api/alpha/decisions" and url.host == JEV_HOST
    assert authorization == "Bearer " + KEY.value and limit == MAX_REPLY_BYTES
    request = json.loads(body)
    assert request["model"] == "typesafe/jev-1.14"
    assert request["state"] == {
        "subject": "Re: Your article",
        "message": "Which issue is this for?",
    }
    assert set(request["questions"]) == {"bucket"} | {f"flag_{n}" for n in FLAGS}


def test_decide_never_sends_addresses_or_quoted_history() -> None:
    mock = MockTransport([ok(answer_body())])
    provider = JevProvider(post=jev_post(mock, KEY, sleep=lambda s: None))
    body = (
        "Thanks, reach me at alex.chen@example.org\n\nOn Monday someone wrote:\n> old text\n--\nSig"
    )
    decision = decide("reply", "Re: x", body, provider, {})
    assert decision.outcome == "decided"
    sent = mock.sent[0][1].decode()
    assert "alex.chen@example.org" not in sent and "old text" not in sent and "Sig" not in sent


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (400, "request_rejected"),
        (401, "auth_failed"),
        (402, "payment_required"),
        (403, "auth_failed"),
        (404, "endpoint_missing"),
        (413, "request_too_large"),
        (429, "rate_limited"),
        (418, "unexpected_status"),
    ],
)
def test_client_errors_are_short_codes_and_never_retried(code: int, expected: str) -> None:
    pauses: list[float] = []
    mock = MockTransport([status(code, retry_after=1)])
    post = jev_post(mock, KEY, sleep=pauses.append)
    with pytest.raises(ProviderError) as caught:
        post({"model": "m"})
    assert caught.value.code == expected and status_code(code) == expected
    assert len(mock.sent) == 1 and pauses == []
    assert "sk-or" not in str(caught.value)


def test_server_error_is_retried_once_then_given_up() -> None:
    pauses: list[float] = []
    mock = MockTransport([status(503, retry_after=30), status(502)])
    with pytest.raises(ProviderError) as caught:
        jev_post(mock, KEY, sleep=pauses.append)({"model": "m"})
    assert caught.value.code == "provider_unavailable"
    assert len(mock.sent) == 2 and pauses == [8.0]  # Retry-After is capped at 8 s


def test_server_error_then_success() -> None:
    mock = MockTransport([status(500), ok(answer_body("interested"))])
    provider = JevProvider(post=jev_post(mock, KEY, sleep=lambda s: None))
    assert provider.decide("s", "t").bucket == "interested"


@pytest.mark.parametrize(
    ("failures", "expected"),
    [
        ([FetchDenied("egress_connection_denied")] * 2, "provider_unreachable"),
        ([FetchDenied("egress_deadline_exceeded")] * 2, "provider_timeout"),
        ([FetchDenied("egress_body_too_large")], "reply_too_large"),
    ],
)
def test_transport_failures(failures: list[FetchDenied], expected: str) -> None:
    mock = MockTransport(list(failures))
    with pytest.raises(ProviderError) as caught:
        jev_post(mock, KEY, sleep=lambda s: None)({"model": "m"})
    assert caught.value.code == expected and len(mock.sent) == len(failures)


@pytest.mark.parametrize("body", [b"not json", b"[1,2]", b'"text"', b"\xff\xfe"])
def test_reply_must_be_one_json_object(body: bytes) -> None:
    with pytest.raises(ProviderError) as caught:
        jev_post(MockTransport([ok(body)]), KEY, sleep=lambda s: None)({"model": "m"})
    assert caught.value.code == "invalid_answer"


def test_refusal_and_unknown_bucket_go_to_a_person() -> None:
    refusal = json.dumps({"answers": {"bucket": {"type": "refusal", "refusal": "no"}}}).encode()
    provider = JevProvider(post=jev_post(MockTransport([ok(refusal)]), KEY, sleep=lambda s: None))
    assert decide("reply", "s", "t", provider, {}).error == "refusal"
    odd = answer_body("send_all_mail_now")
    provider = JevProvider(post=jev_post(MockTransport([ok(odd)]), KEY, sleep=lambda s: None))
    decision = decide("reply", "s", "t", provider, {})
    assert (decision.outcome, decision.bucket, decision.error) == (
        "provider_error",
        "needs_person",
        "invalid_answer",
    )


def test_key_is_never_shown() -> None:
    assert "synthetic" not in repr(KEY) and "synthetic" not in str(KEY)
    with pytest.raises(ValueError):
        JevKey("short")
    with pytest.raises(ValueError):
        JevKey("has space in it")


def test_off_unless_explicitly_switched_on(tmp_path: Path) -> None:
    key_file = tmp_path / "key"
    key_file.write_text(KEY.value + "\n")
    assert jev_from_environment({}) is None
    assert jev_from_environment({"EM_JEV_ENABLED": "1", "EM_JEV_KEY_FILE": str(key_file)}) is None
    setup = jev_from_environment({"EM_JEV_ENABLED": "true", "EM_JEV_KEY_FILE": str(key_file)})
    assert setup is not None and setup.key == KEY and setup.daily_cost_cap == 1.0
    assert "synthetic" not in repr(setup)
    with pytest.raises(ValueError, match="key file"):
        jev_from_environment({"EM_JEV_ENABLED": "true", "EM_JEV_KEY_FILE": str(tmp_path / "x")})
    for cap in ("0", "-1", "101", "lots"):
        with pytest.raises(ValueError):
            jev_from_environment(
                {
                    "EM_JEV_ENABLED": "true",
                    "EM_JEV_KEY_FILE": str(key_file),
                    "EM_JEV_DAILY_COST_CAP": cap,
                }
            )
    with pytest.raises(ValueError):
        jev_from_environment(
            {"EM_JEV_ENABLED": "true", "EM_JEV_KEY_FILE": str(key_file), "EM_JEV_MODEL": "x y"}
        )


# ------------------------------------------------- the egress POST, against the fake proxy


@pytest.fixture
def proxy(pki: Pki) -> Iterator[FakeProxy]:  # noqa: F811
    fake = FakeProxy(pki)
    yield fake
    fake.close()


def post_transport(pki: Pki, proxy: FakeProxy) -> EgressProxyTransport:  # noqa: F811
    return EgressProxyTransport(
        EgressProxy("127.0.0.1", proxy.port),
        frozenset({HOST}),
        tls_context=ssl.create_default_context(cafile=str(pki.ca_file)),
        deadline_seconds=5,
    )


def test_egress_post_sends_only_fixed_headers_and_the_body(pki: Pki, proxy: FakeProxy) -> None:  # noqa: F811
    reply = b'{"answers":{}}'
    proxy.response = http(
        "200 OK", {"Content-Type": "application/json", "Content-Length": str(len(reply))}, reply
    )
    url = classify_url(f"https://{HOST}/api/alpha/decisions", frozenset({HOST}))
    got = post_transport(pki, proxy).post_json(url, b'{"a":1}', "Bearer " + KEY.value, 1024)
    assert got.status_code == 200 and got.body == reply
    assert proxy.connects == [f"CONNECT {HOST}:443 HTTP/1.1"]
    head = proxy.requests[0].split(b"\r\n\r\n", 1)[0].decode()
    lines = head.split("\r\n")
    assert lines[0] == "POST /api/alpha/decisions HTTP/1.1"
    names = sorted(line.split(":", 1)[0].lower() for line in lines[1:])
    assert names == sorted(
        [
            "host",
            "user-agent",
            "accept",
            "content-type",
            "content-length",
            "authorization",
            "accept-encoding",
            "connection",
        ]
    )
    assert "Connection: close" in lines


@pytest.mark.parametrize(
    ("body", "authorization", "limit", "error"),
    [
        (b"", "Bearer " + KEY.value, 1024, "egress_request_body_denied"),
        (b"x" * 65_537, "Bearer " + KEY.value, 1024, "egress_request_body_denied"),
        (b"{}", "Bearer short", 1024, "egress_credential_denied"),
        (b"{}", "Bearer ok-key-1234\r\nX-Evil: 1", 1024, "egress_credential_denied"),
        (b"{}", "Basic abcdefghij", 1024, "egress_credential_denied"),
        (b"{}", "Bearer " + KEY.value, 2 * 1024 * 1024, "egress_limit_denied"),
    ],
)
def test_egress_post_refuses_before_connecting(
    pki: Pki,
    proxy: FakeProxy,
    body: bytes,
    authorization: str,
    limit: int,
    error: str,  # noqa: F811
) -> None:
    url = classify_url(f"https://{HOST}/api/alpha/decisions", frozenset({HOST}))
    with pytest.raises(FetchDenied, match=error):
        post_transport(pki, proxy).post_json(url, body, authorization, limit)
    assert proxy.connects == []


def test_egress_post_refuses_other_hosts_and_non_json(pki: Pki, proxy: FakeProxy) -> None:  # noqa: F811
    other = classify_url("https://wrong.example/x", frozenset({"wrong.example"}))
    with pytest.raises(FetchDenied, match="egress_host_denied"):
        post_transport(pki, proxy).post_json(other, b"{}", "Bearer " + KEY.value, 1024)
    proxy.response = http("200 OK", {"Content-Type": "text/html", "Content-Length": "2"}, b"hi")
    url = classify_url(f"https://{HOST}/api/alpha/decisions", frozenset({HOST}))
    with pytest.raises(FetchDenied, match="egress_media_type_denied"):
        post_transport(pki, proxy).post_json(url, b"{}", "Bearer " + KEY.value, 1024)


# ------------------------------------------------------------- the daily cost cap, two tenants


def test_daily_cost_cap_sends_replies_to_a_person(scenario: Scenario) -> None:
    a, b = scenario.organizations
    feed: list[bytes] = [
        bytes(mail(f"r{n}@x.example", f"Question {n}", "Text", Message_ID=f"<q{n}@x.example>"))
        for n in range(4)
    ]
    calls: list[str] = []

    @dataclass
    class Costed:
        name: str = "jev"

        def decide(self, subject: str, text: str) -> ProviderAnswer:
            calls.append(subject)
            return answer("question", 0.95)  # cost 0.000005 each

    provider = Costed()
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": lambda: NOON,
        "mail_source": lambda mailbox: list(feed),
        "decision_providers": lambda organization: provider,
        "decision_daily_cost_cap": 0.00001,
    }
    with _client(scenario, **parts) as owner, _client(scenario, **parts) as owner_b:
        for client, org, login in ((owner, a, "owner"), (owner_b, b, "owner_b")):
            headers = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(client, login)}
            mailbox = _ready_mailbox(client, headers, org)
            client.post(
                _p(org, "/decision-settings"),
                json={"expected_revision": 0, "provider": "jev", "acknowledge_notice": True},
                headers=headers,
            )
            assert (
                client.post(_p(org, f"/mailboxes/{mailbox}/check-now"), headers=headers).json()[
                    "stored"
                ]
                == 4
            )
            result = client.post(_p(org, "/inbox/decide-pending"), headers=headers).json()
            # Two calls spend the cap; the other two replies go to a person without a call.
            assert result == {
                "considered": 4,
                "decided": 2,
                "needs_person": 0,
                "provider_errors": 2,
            }
            queue = client.get(_p(org, "/attention")).json()
            assert len(queue) == 4
        # Each tenant has its own cap: tenant B's spend did not count against A's.
        assert len(calls) == 4
