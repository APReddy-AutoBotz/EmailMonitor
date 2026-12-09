"""The email ladder's landing-page step with Crossref (WP-2.3, owner decision 2026-12-09).

Europe PMC gives an article's DOI but not its publisher page. The page link is read
from the Crossref work record (``resource.primary.URL``, registered by the
publisher; never built from the DOI). The page is fetched only through the
tenant's ``PublisherHostPolicy`` (``fetching.publisher_gateway``): host approved for
the tenant and on the owner-approved proxy allow list, robots.txt, per-host pace,
stop rules, no redirects followed. The bytes are parsed by ``parse_citation_page``;
an address is kept only when it appears in its evidence excerpt (``LadderContact``).

Every request is counted: one Crossref lookup per article, then robots.txt (once per
host per day) and the page itself. Nothing here runs at import or opens a socket on
its own; the clients are injected.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from emailmonitor.discovery.email_ladder import StepResult, from_page
from emailmonitor.extraction.citation_meta import PageObservation, parse_citation_page
from emailmonitor.fetching.publisher_policy import (
    Admission,
    FetchResult,
    PublisherHostPolicy,
)
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.scholarly_live import Crossref


@dataclass(frozen=True)
class LandingLink:
    url: str | None
    requests: int
    outcome: str  # "ok", "no_landing_url", "not_found", or a refusal reason


def landing_link(doi: str | None, crossref: Crossref) -> LandingLink:
    """The publisher page Crossref has for ``doi`` (one request), or why there is none."""
    if not doi:
        return LandingLink(None, 0, "no_doi")
    try:
        hit = crossref.work(doi)
    except FetchDenied as error:
        # crossref_doi_invalid is refused before any request.
        spent = 0 if str(error) == "crossref_doi_invalid" else 1
        return LandingLink(None, spent, str(error))
    if hit is None:
        return LandingLink(None, 1, "not_found")
    if hit.landing_url is None:
        return LandingLink(None, 1, "no_landing_url")
    return LandingLink(hit.landing_url, 1, "ok")


def landing_page_step(
    policy: PublisherHostPolicy,
    organization: UUID,
    *,
    parse: Callable[[bytes, str], PageObservation] = parse_citation_page,
    sleep: Callable[[float], None] | None = None,
) -> Callable[[str], StepResult]:
    """The ladder's ``landing_page`` callable for one tenant's run."""

    def step(url: str) -> StepResult:
        before = sum(policy.requests.values())
        try:
            if sleep is None:
                result = policy.fetch(organization, url)
            else:
                result = policy.fetch(organization, url, sleep=sleep)
        except FetchDenied as error:
            return StepResult(requests=_spent(policy, before), outcome=f"refused:{error}")
        spent = _spent(policy, before)
        if isinstance(result, Admission):
            reason = result.refusal.value if result.refusal is not None else "refused"
            return StepResult(requests=spent, outcome=f"refused:{reason}")
        host = (urlsplit(url).hostname or "").lower()
        stopped = policy.stopped(organization, host) if host else None
        if stopped is not None:
            return StepResult(requests=spent, outcome=f"stopped:{stopped}")
        if not isinstance(result, FetchResult) or result.status != 200:
            status = getattr(result, "status", 0)
            return StepResult(requests=spent, outcome=f"http_{status}")
        try:
            observation = parse(result.body, url)
        except FetchDenied as error:
            return StepResult(requests=spent, outcome=f"unparsed:{error}")
        return StepResult(
            contacts=from_page(observation),
            requests=spent,
            pdf_url=observation.pdf_url,
            outcome="ok",
        )

    return step


def _spent(policy: PublisherHostPolicy, before: int) -> int:
    return sum(policy.requests.values()) - before
