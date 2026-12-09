"""Landing-page step inside a live Europe PMC article attempt (doc 98 work package 3).

Runs after the article's JATS observation is committed and before associations are
derived, inside the same execution lease (``LiveEuropePmcJourney.process``). It makes
no request at all unless every condition holds:

* the JATS observation has no corresponding-author address (the ladder stops there);
* the observation names a DOI;
* this tenant has at least one publisher host that is approved for it in SQL
  (read again for every article, so a revocation applies to the next article) and
  is on the owner-approved proxy allow list;
* no page record exists yet for the article (a retried attempt does not ask again).

Then it asks Crossref for the publisher-registered page link (one request) and, only
when that host is one of the tenant's fetchable hosts, runs the ladder's
landing-page step once (robots.txt, per-host pace, stop rules, no redirects). The
page bytes are parsed by the network-none parser (``SpoolParser.page``). One page
record is committed per article; the database guard repeats the tenant, host,
lease and evidence checks (migration ``0033``).

Page content is data. Nothing in it is followed except as a typed observation, and
an address is kept only inside its evidence excerpt.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from emailmonitor.config import Settings
from emailmonitor.discovery.email_ladder import JATS_CORRESPONDING
from emailmonitor.discovery.landing_step import landing_link, landing_page_step
from emailmonitor.extraction.citation_meta import PageObservation
from emailmonitor.extraction.jats_retained import RetainedJats
from emailmonitor.extraction.page_record import PageRecord, commit_page, read_pages
from emailmonitor.fetching.publisher_gateway import fetchable_hosts
from emailmonitor.fetching.publisher_policy import PublisherHostPolicy
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.parsing.page_protocol import PageExpectation
from emailmonitor.progress.service import Progress
from emailmonitor.sources.publisher_hosts import approved_hosts
from emailmonitor.sources.scholarly_live import Crossref, _doi

_REASON = re.compile(r"[a-z0-9_]{1,64}")
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+")

PageParser = Callable[[Settings, bytes, PageExpectation], PageObservation]
PolicyFactory = Callable[[UUID, frozenset[str]], PublisherHostPolicy]


def _emit(record: dict[str, object]) -> None:
    print(json.dumps(record, sort_keys=True, separators=(",", ":")), file=sys.stderr, flush=True)


def outcome_code(outcome: str) -> str:
    """The step's outcome as the bounded vocabulary the page record accepts."""
    if outcome == "ok" or re.fullmatch(r"http_[0-9]{3}", outcome):
        return outcome
    kind, _, reason = outcome.partition(":")
    if kind not in ("refused", "stopped", "unparsed"):
        return "refused:other"
    return f"{kind}:{reason}" if _REASON.fullmatch(reason) else f"{kind}:other"


def jats_has_corresponding(observation: RetainedJats) -> bool:
    return any(c.association_basis in JATS_CORRESPONDING for c in observation.candidates)


@dataclass
class LandingPages:
    """One per live worker process; the process serves one tenant."""

    crossref: Crossref
    policy_for: PolicyFactory
    proxy_allowlist: frozenset[str]
    parser: PageParser
    max_pace_wait_seconds: float
    sleep: Callable[[float], None] | None = None

    def __post_init__(self) -> None:
        self._policy: PublisherHostPolicy | None = None
        self._hosts: frozenset[str] = frozenset()

    def _policy_for(self, org: UUID, hosts: frozenset[str]) -> PublisherHostPolicy:
        # Kept across articles so robots.txt, pace and stops hold for the whole run.
        # A changed host set (an approval or revocation) builds a fresh policy.
        if self._policy is None or hosts != self._hosts:
            self._policy, self._hosts = self.policy_for(org, hosts), hosts
        return self._policy

    def _bounded_sleep(self, seconds: float) -> None:
        if seconds > self.max_pace_wait_seconds:
            raise FetchDenied("publisher_pace_wait_exceeded")
        if self.sleep is None:
            import time

            time.sleep(seconds)
        else:
            self.sleep(seconds)

    def run(
        self, progress: Progress, org: UUID, job: UUID, article_url: str, row: dict[str, object]
    ) -> str:
        """Returns what happened, as a short code; commits at most one page record."""
        observation = RetainedJats.model_validate_json(json.dumps(row["observation"]))
        if jats_has_corresponding(observation):
            return "jats_corresponding"
        doi = _doi(observation.preferred_metadata.doi)
        if doi is None:
            return "no_doi"
        with progress.discovery._tenant(org, Capability.READ_ORGANIZATION) as (connection, _):
            hosts = fetchable_hosts(approved_hosts(connection, org), self.proxy_allowlist)
        if not hosts:
            return "no_fetchable_host"
        if any(r["article_url"] == article_url for r in read_pages(progress, org, job)):
            return "already_recorded"
        link = landing_link(doi, self.crossref)
        if link.url is None:
            _emit({"event": "landing_link", "outcome": _code(link.outcome)})
            return "no_landing_url"
        host = (urlsplit(link.url).hostname or "").lower()
        if host not in hosts:
            # The host name only (never the path): shows where the article really lives.
            _emit({"event": "landing_link", "outcome": "host_not_fetchable", "host": _host(host)})
            return "host_not_fetchable"
        parsed: list[PageObservation] = []

        def parse(body: bytes, url: str) -> PageObservation:
            try:
                expected = PageExpectation(
                    page_url=url, content_digest=hashlib.sha256(body).hexdigest()
                )
            except ValueError:
                raise FetchDenied("page_url_shape_denied") from None
            observed = self.parser(progress.settings, body, expected)
            parsed.append(observed)
            return observed

        step = landing_page_step(
            self._policy_for(org, hosts), org, parse=parse, sleep=self._bounded_sleep
        )
        result = step(link.url)
        outcome = outcome_code(result.outcome)
        page = parsed[-1] if parsed and outcome == "ok" else None
        if outcome == "ok" and page is None:
            outcome = "unparsed:other"
        try:
            record = PageRecord(
                page_url=link.url,
                crossref_doi=doi,
                outcome=outcome,
                page_digest=None if page is None else page.content_digest,
                observation=page,
            )
        except ValueError:
            _emit({"event": "landing_page", "outcome": "record_invalid"})
            return "record_invalid"
        commit_page(progress, org, job, article_url, record)
        _emit({"event": "landing_page", "outcome": outcome, "requests": result.requests})
        return outcome


def _host(value: str) -> str:
    return value if _HOST.fullmatch(value) else "other"


def _code(value: str) -> str:
    return value if _REASON.fullmatch(value) else "other"
