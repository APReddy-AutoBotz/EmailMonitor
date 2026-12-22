"""Live Europe PMC work in the durable job path (WP-1.5d option A, document 96 section 7).

Selected by ``ExecutionDispatcher`` only for a server-claimed work item whose URL is
an exact Europe PMC search or full-text URL, and only when the deployment composed a
live gateway. Every check of the fixture path applies, plus the live gate at each
step: the process configuration (``Settings.live_sources``), the tenant's own
``tenant_live_sources`` row and current approved live policy (SQL
``live_source_admitted``), and the job's server-chosen ``europe-pmc-live`` source.

Article full text comes from Europe PMC, or from the PMC Cloud Service when the
tenant's approved policy names that host too and the worker is set up for it.

Search pages: the planned URL is fetched once through the gateway (egress proxy,
throttle, back-off, stop on 401/403); only full-text URLs built from PMCIDs of
open-access hits held in Europe PMC become article work, and the next page is the
same search with the provider's cursor. Links inside responses are never requested.
Articles: the full text is fetched once, parsed in the network-none sandbox and
retained under the fetch-time digest (``OaExtraction.isolated_live``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from emailmonitor.administration.admission import Admission
from emailmonitor.discovery.planning import LIVE_SOURCE
from emailmonitor.discovery.search import SearchPage
from emailmonitor.discovery.state import DiscoveryState
from emailmonitor.extraction.jats_retained import live_full_text_pmcid
from emailmonitor.extraction.jats_service import JatsParser, OaExtraction
from emailmonitor.fetching.europepmc import EuropePmcRequest
from emailmonitor.fetching.safety import FetchDenied, IsolationUnavailable
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.progress.binding import bound
from emailmonitor.progress.service import Progress, Work
from emailmonitor.sources.europepmc_search import EuropePmcSearchPage, next_page_url
from emailmonitor.sources.openaccess import PmcIdentifier, open_access_url
from emailmonitor.sources.pmc_cloud import PmcCloudRequest, pmc_cloud_pmcid

if TYPE_CHECKING:
    from emailmonitor.progress.landing import LandingPages

SEARCH_URL = re.compile(r"https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?[^#\s]+")
# SearchPage.articles holds at most 500 URLs; a planned page holds at most 100 hits.
MAX_PAGE_ARTICLES = 100


class LiveGateway(Protocol):
    """The deployment's live Europe PMC gateway (``EuropePmcLiveGateway``)."""

    def search_at(self, url: str) -> tuple[EuropePmcSearchPage, str]: ...

    def fetch(self, request: EuropePmcRequest) -> object: ...


class CloudGateway(Protocol):
    """The deployment's PMC Cloud Service gateway (``PmcCloudGateway``, document 113)."""

    def fetch(self, request: EuropePmcRequest) -> object: ...


def is_live_url(url: str) -> bool:
    return live_full_text_pmcid(url) is not None or SEARCH_URL.fullmatch(url) is not None


def search_page(
    url: str, page: EuropePmcSearchPage, digest: str, *, cloud: bool = False
) -> SearchPage:
    """The durable discovery observation for one fetched live search page.

    With ``cloud`` the article work names the PMC Cloud Service URL of each hit."""
    articles: list[str] = []
    for hit in page.hits[:MAX_PAGE_ARTICLES]:
        if hit.full_text_xml_available and hit.pmcid is not None:
            identifier = PmcIdentifier(value=hit.pmcid)
            article = (
                PmcCloudRequest(pmcid=identifier).url if cloud else open_access_url(identifier)
            )
            if live_full_text_pmcid(article) is not None and article not in articles:
                articles.append(article)
    next_url = (
        None
        if page.exhausted or page.next_cursor_mark is None
        else next_page_url(url, page.next_cursor_mark)
    )
    return SearchPage(
        url=url,
        digest=digest,
        articles=articles,
        next_url=next_url,
        reported_total=min(page.hit_count, 1_000_000),
        exhausted=next_url is None,
        selector_valid=True,
    )


class LiveEuropePmcJourney:
    def __init__(
        self,
        progress: Progress,
        gateway: LiveGateway,
        *,
        parser: JatsParser | None = None,
        landing: LandingPages | None = None,
        cloud: CloudGateway | None = None,
    ) -> None:
        if "europe-pmc" not in progress.settings.live_sources:
            raise IsolationUnavailable("live_source_not_configured")
        self.progress, self.gateway, self.parser = progress, gateway, parser
        # Document 113: composed only when the worker configuration names its approval.
        self.cloud = cloud
        # Document 98 WP3: the landing-page step, composed only when the worker is
        # configured with the operator contact and the publisher proxy hosts.
        self.landing = landing
        self.oa = OaExtraction(progress.database, progress.token, progress.settings)

    def _full_text(self, url: str) -> bytes:
        pmcid = live_full_text_pmcid(url)
        if pmcid is None:
            raise AuthorizationDenied()
        identifier = PmcIdentifier(value=pmcid)
        if pmc_cloud_pmcid(url) is not None:
            if self.cloud is None:
                raise FetchDenied("pmc_cloud_not_configured")
            response = self.cloud.fetch(PmcCloudRequest(pmcid=identifier))
        else:
            response = self.gateway.fetch(EuropePmcRequest(pmcid=identifier))
        body = getattr(response, "body", None)
        if type(body) is not bytes:
            raise AuthorizationDenied()
        return body

    def process(self, work: Work, *, after_observation: Callable[[], None] | None = None) -> str:
        if after_observation is not None and not callable(after_observation):
            raise TypeError("Trusted completion callback required")
        if not is_live_url(work.url):
            raise AuthorizationDenied()
        lease = work.lease
        org, job = lease.organization, lease.job
        with bound(lease):
            current, request = self.progress.discovery.read_for_work(org, job)
            # The job's source is chosen by the server at planning time; a live URL
            # never runs under another source, and reuse never acquires live bytes.
            if current["source_id"] != LIVE_SOURCE or request.reuse is not None:
                raise AuthorizationDenied()
            revision = int(str(current["revision"]))
            if work.kind == "discover":
                if live_full_text_pmcid(work.url) is not None:
                    raise AuthorizationDenied()
                state = DiscoveryState.model_validate(current["checkpoint"])
                if work.url not in state.pages:
                    if work.url != state.next_url:
                        raise AuthorizationDenied()
                    # Search authority (process, policy, tenant row) before any request.
                    # The service is chosen once per page: the tenant's approved policy
                    # must name the PMC Cloud host and this worker must be set up for it.
                    approved = self.progress.discovery.prepare_live_search(org, job, work.url)
                    cloud = approved and self.cloud is not None
                    with Admission(
                        self.progress.database, self.progress.token, self.progress.settings
                    ).fixture(org, job, work.url):
                        page, digest = self.gateway.search_at(work.url)
                    self.progress.discovery.commit(
                        org, job, revision, search_page(work.url, page, digest, cloud=cloud)
                    )
                return self.progress.finish(work)
            if live_full_text_pmcid(work.url) is None:
                raise AuthorizationDenied()
            existing = next(
                (
                    r
                    for r in self.progress.extraction.read(org, job)
                    if r["article_url"] == work.url
                ),
                None,
            )
            if existing is None:
                existing = self.oa.isolated_live(
                    org, job, work.url, revision, self._full_text, parser=self.parser
                )
            if self.landing is not None:
                # Same lease: the page record's guard requires this execution item.
                self.landing.run(self.progress, org, job, work.url, existing)
            if after_observation is not None:
                after_observation()
            batch = self.progress.associations.derive(
                org, job, work.url, int(str(existing["revision"]))
            )
            return self.progress.finish(work, batch)
