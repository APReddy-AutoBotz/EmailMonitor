"""Publisher page gateway: host policy + per-tenant approvals + egress proxy (WP-2.3/2.4).

Composes the pieces the email ladder's landing-page step needs, without wiring them
into a job yet:

* ``TenantApprovedHosts``: the tenant's hosts approved in SQL (migration 0032,
  ``sources.publisher_hosts.approved_hosts``), read once per run;
* ``PublisherHostPolicy`` (PR #90): exact https URL, tenant approval, proxy allow
  list, stop rules, robots.txt and the per-host interval;
* ``publisher_transport``: the egress proxy, one connection per host, no redirects.

The transport is built only for hosts that are both approved for the tenant and on
the owner-approved proxy allow list (decision D2). The URL classifier still admits
only query-free paths on those hosts, so a page whose address needs a query string
(for example PLOS ``article?id=``) is refused here rather than requested. A redirect
is never followed: it is reported as status 302 with no location, and the ladder
moves on. Nothing in this module runs at import time or opens a connection until
``fetch`` is called.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final, Protocol
from uuid import UUID

from emailmonitor.fetching.egress import RequestTiming, publisher_transport
from emailmonitor.fetching.publisher_policy import (
    FetchResult,
    HostPolicyError,
    PublisherHostPolicy,
    normalise_host,
    user_agent,
)
from emailmonitor.fetching.safety import FetchDenied, SafeURL, classify_url
from emailmonitor.sources.europepmc_live import TransportReply
from emailmonitor.sources.policy import Operation

MAX_PAGE_BYTES: Final = 2 * 1024 * 1024
REDIRECT_STATUS: Final = 302


class PageTransport(Protocol):
    allowed_hosts: frozenset[str]

    def get(self, url: SafeURL, operation: Operation, max_bytes: int) -> TransportReply: ...


@dataclass(frozen=True)
class TenantApprovedHosts:
    """One tenant's approved hosts, as ``PublisherHostPolicy`` asks for them."""

    organization: UUID
    hosts: frozenset[str]

    def approved(self, organization: UUID, host: str) -> bool:
        return organization == self.organization and host in self.hosts


def fetchable_hosts(approved: Iterable[str], proxy_allowlist: frozenset[str]) -> frozenset[str]:
    """Hosts approved for the tenant AND on the proxy allow list; others never get a socket."""
    hosts = set()
    for host in approved:
        try:
            name = normalise_host(host)
        except HostPolicyError:
            continue
        if name in proxy_allowlist:
            hosts.add(name)
    return frozenset(hosts)


def transport_fetch(transport: PageTransport) -> Callable[[str], FetchResult]:
    """Adapts the egress transport to the policy's ``Fetch`` (one GET, no redirects)."""

    def fetch(url: str) -> FetchResult:
        safe = classify_url(url, transport.allowed_hosts)
        try:
            reply = transport.get(safe, Operation.HTML, MAX_PAGE_BYTES)
        except FetchDenied as error:
            if str(error) == "egress_redirect_refused":
                return FetchResult(REDIRECT_STATUS)
            raise
        headers = {"content-type": reply.media_type}
        if reply.retry_after_seconds is not None:
            headers["retry-after"] = str(int(reply.retry_after_seconds))
        return FetchResult(reply.status_code, reply.body, headers)

    return fetch


def publisher_gateway(
    organization: UUID,
    approved: Iterable[str],
    proxy_allowlist: frozenset[str],
    contact: str | None,
    proxy_url: str | None,
    *,
    transport: PageTransport | None = None,
    on_timing: Callable[[RequestTiming], None] | None = None,
    deadline_seconds: float | None = None,
) -> PublisherHostPolicy:
    """The policy for one tenant's run. ``transport`` is injected in tests only."""
    agent = user_agent(contact)
    hosts = fetchable_hosts(approved, proxy_allowlist)
    if not hosts:
        raise FetchDenied("publisher_hosts_unavailable")
    page_transport = (
        transport
        if transport is not None
        else publisher_transport(
            proxy_url,
            hosts,
            agent,
            on_timing,
            **({} if deadline_seconds is None else {"deadline_seconds": deadline_seconds}),
        )
    )
    if not page_transport.allowed_hosts <= hosts:
        raise FetchDenied("publisher_transport_scope_denied")
    return PublisherHostPolicy(
        TenantApprovedHosts(organization, hosts),
        proxy_allowlist,
        transport_fetch(page_transport),
    )
