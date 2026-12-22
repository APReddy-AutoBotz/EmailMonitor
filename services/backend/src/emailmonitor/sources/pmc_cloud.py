"""PubMed Central (PMC) Cloud Service: full-text JATS from NLM's public bucket.

Owner decisions 2026-12-22 (document 113): a faster way to read the articles that Europe
PMC search finds, first as a measured trial and then for searches started in the app.
NLM names it as an approved route for bulk retrieval; it is free and needs no login. It
serves full text only, so search stays with Europe PMC.

The gateway follows every rule of :class:`EuropePmcLiveGateway` (approval record, at
least 1 s between request starts, back-off on 429/503, stop on 401/403, size ceiling,
digest) with its own approval, throttle and back-off state. Only the typed URL below
is requested; the bucket is never listed. A PMCID is read at article version 1:
a later version, if any, is not looked for.
"""

from __future__ import annotations

import hashlib
import re
from typing import ClassVar, Literal

from emailmonitor.fetching.europepmc import MAX_BYTES, EuropePmcRequest, EuropePmcResponse
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.sources.europepmc_live import EuropePmcLiveGateway
from emailmonitor.sources.policy import Operation

PMC_CLOUD_HOST = "pmc-oa-opendata.s3.amazonaws.com"
PMC_CLOUD_HOSTS = frozenset({PMC_CLOUD_HOST})
# The bucket labels every object as plain bytes; the content is checked instead.
PMC_CLOUD_MEDIA_TYPES = frozenset({"binary/octet-stream", "application/xml", "text/xml"})


_URL = re.compile(
    r"https://pmc-oa-opendata\.s3\.amazonaws\.com/(PMC[0-9]{3,10})\.1/\1\.1\.xml", re.ASCII
)


def pmc_cloud_pmcid(url: object) -> str | None:
    """PMCID of an exact bucket URL, else None (SQL ``pmc_cloud_pmcid``, migration 0066)."""
    match = _URL.fullmatch(url) if isinstance(url, str) else None
    return match.group(1) if match else None


class PmcCloudRequest(EuropePmcRequest):
    @property
    def path(self) -> str:
        version = f"{self.pmcid.value}.1"
        return f"/{version}/{version}.xml"

    @property
    def url(self) -> str:
        return f"https://{PMC_CLOUD_HOST}{self.path}"


class PmcCloudGateway(EuropePmcLiveGateway):
    """Full text only: a search URL is refused because its host is not in ``hosts``."""

    source: ClassVar[Literal["europe_pmc", "pmc_cloud"]] = "pmc_cloud"
    hosts: ClassVar[frozenset[str]] = PMC_CLOUD_HOSTS

    def fetch(self, request: EuropePmcRequest) -> EuropePmcResponse:
        cloud = PmcCloudRequest(pmcid=request.pmcid)
        reply = self._get(cloud.url, Operation.XML, MAX_BYTES)
        if reply.status_code == 404:
            raise FetchDenied("pmc_cloud_full_text_not_found")
        if reply.status_code != 200:
            raise FetchDenied(f"pmc_cloud_http_{reply.status_code}")
        if reply.media_type not in PMC_CLOUD_MEDIA_TYPES or not reply.body.removeprefix(
            b"\xef\xbb\xbf"
        ).lstrip().startswith(b"<"):
            raise FetchDenied("invalid_media_type_not_xml")
        return EuropePmcResponse(
            request=cloud,
            status_code=reply.status_code,
            media_type="application/xml",
            body=reply.body,
            content_digest=hashlib.sha256(reply.body).hexdigest(),
            elapsed_ms=min(max(reply.elapsed_ms, 0), 300_000),
        )
