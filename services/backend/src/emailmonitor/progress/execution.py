"""Trusted application execution composition; never selected by a message body.

The same dispatcher is used after the normal durable claim. Deployments may supply
an executor factory as Python composition only. The existing fixture services and
provider binding still independently enforce their current configuration/authority;
registering a factory does not enable live sources or grant a source permission.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from emailmonitor.extraction.jats_service import JatsParser
from emailmonitor.extraction.pdf_service import PdfParser
from emailmonitor.extraction.provider_xml import XmlParser
from emailmonitor.progress.live import CloudGateway, LiveEuropePmcJourney, LiveGateway, is_live_url
from emailmonitor.progress.provider import ProviderDispatch, ProviderJourney
from emailmonitor.progress.service import Progress, Work
from emailmonitor.progress.tooltip import TOOLTIP_URL, TooltipDispatch, TooltipJourney
from emailmonitor.sources.provider_documents import URLS

if TYPE_CHECKING:
    from emailmonitor.progress.landing import LandingPages


class Executor(Protocol):
    def process(
        self, work: Work, *, after_observation: Callable[[], None] | None = None
    ) -> str: ...


type ExecutorFactory = Callable[[Progress], Executor]


class ExecutionDispatcher:
    def __init__(
        self,
        progress: Progress,
        provider: ProviderDispatch | None = None,
        *,
        tooltip: TooltipDispatch | None = None,
        parser: XmlParser | None = None,
        pdf_parser: PdfParser | None = None,
        live: LiveGateway | None = None,
        live_parser: JatsParser | None = None,
        landing: LandingPages | None = None,
        cloud: CloudGateway | None = None,
    ) -> None:
        self.progress = progress
        # WP-1.5d: a live gateway is Python composition only (production worker with
        # an approved live source); the journey itself refuses without that config.
        self.live = (
            LiveEuropePmcJourney(progress, live, parser=live_parser, landing=landing, cloud=cloud)
            if live is not None
            else None
        )
        self.pdf_parser = pdf_parser
        self.tooltip = TooltipJourney(progress, tooltip) if tooltip is not None else None
        if parser is not None and provider is None:
            raise ValueError("Parser capability requires controlled provider")
        self.provider = (
            (
                ProviderJourney(progress, provider, parser=parser)
                if parser is not None
                else ProviderJourney(progress, provider)
            )
            if provider is not None
            else None
        )

    def process(self, work: Work, *, after_observation: Callable[[], None] | None = None) -> str:
        # Only a server-claimed Work can reach here from broker.process. Never
        # infer a transport from a caller's URL, import path, headers or credentials.
        if self.live is not None and is_live_url(work.url):
            return self.live.process(work, after_observation=after_observation)
        if self.provider is not None and work.url in URLS:
            return self.provider.process(work, after_observation=after_observation)
        if self.tooltip is not None and work.kind == "article" and work.url == TOOLTIP_URL:
            return self.tooltip.process(work, after_observation=after_observation)
        # Default is unchanged, including explicit refusal of provider URLs.
        # Provider exceptions deliberately cannot fall back to authored fixture bytes.
        if self.pdf_parser is not None:
            return self.progress.process_fixture(
                work, after_observation, pdf_parser=self.pdf_parser
            )
        return self.progress.process_fixture(work, after_observation)
