"""Live scholarly API connectors (WP-2.1): PubMed E-utilities, OpenAlex, Crossref
and Unpaywall.

Each connector is one :class:`ScholarlyApiClient` for one exact API host. It sends
only typed requests (``fetching.api_grammar``) through an injected
:class:`ProtectedTransport` (in production the egress proxy transport), one at a
time behind a per-source throttle, and:

* honours ``Retry-After`` on 429 and 503 (never shorter than the throttle interval,
  never longer than an hour), and refuses requests while that pause lasts;
* stops the source for the life of the client on 401 or 403;
* stops for the rest of the UTC day once the configured daily request budget is
  used (Unpaywall's cap is always below 100,000 a day);
* takes keys and the contact address from configuration (decision D4) as secret
  values that never appear in a repr, an error message or a log line.

Nothing here enables a source. A host still needs the owner's approval and an
entry in the egress proxy allowlist (CLAUDE.md rule 4); until then the proxy
refuses it. Content from these APIs is data, never instructions.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlencode, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from emailmonitor.fetching.api_grammar import (
    CROSSREF_HOST,
    DOI_PATH,
    OPENALEX_HOST,
    PUBMED_HOST,
    UNPAYWALL_HOST,
    api_query,
)
from emailmonitor.fetching.safety import FetchDenied, classify_url
from emailmonitor.sources.europepmc_live import ProtectedTransport, SourceThrottle, TransportReply
from emailmonitor.sources.policy import Operation

MAX_JSON_BYTES = 5_242_880
MAX_BACKOFF_SECONDS = 3600.0
UNPAYWALL_DAILY_CAP = 99_999
TOOL = "emailmonitor"


class ScholarlySource(StrEnum):
    PUBMED = "pubmed"
    OPENALEX = "openalex"
    CROSSREF = "crossref"
    UNPAYWALL = "unpaywall"


@dataclass(frozen=True)
class SourceSpec:
    host: str
    # Floors the configuration cannot go below (document 94 WP-2.1: PubMed 3 req/s
    # without a key and 10 with one, "configured lower").
    min_interval_seconds: float
    min_interval_with_key_seconds: float
    max_daily_budget: int
    contact_required: bool


SPECS: Mapping[ScholarlySource, SourceSpec] = {
    ScholarlySource.PUBMED: SourceSpec(PUBMED_HOST, 0.5, 0.2, 100_000, False),
    ScholarlySource.OPENALEX: SourceSpec(OPENALEX_HOST, 0.2, 0.2, 100_000, False),
    ScholarlySource.CROSSREF: SourceSpec(CROSSREF_HOST, 0.2, 0.2, 100_000, True),
    ScholarlySource.UNPAYWALL: SourceSpec(UNPAYWALL_HOST, 0.2, 0.2, UNPAYWALL_DAILY_CAP, True),
}


class ScholarlyConfig(BaseModel):
    """One source's configuration (D4). Secrets are ``SecretStr`` and never shown."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: ScholarlySource
    daily_budget: int = Field(ge=1)
    min_interval_seconds: float = Field(gt=0, le=3600, allow_inf_nan=False)
    api_key: SecretStr | None = None
    contact_email: SecretStr | None = None

    @model_validator(mode="after")
    def bounded(self) -> ScholarlyConfig:
        spec = SPECS[self.source]
        floor = (
            spec.min_interval_with_key_seconds
            if self.api_key is not None
            else spec.min_interval_seconds
        )
        if self.min_interval_seconds < floor:
            raise ValueError("Request interval below the source floor")
        if self.daily_budget > spec.max_daily_budget:
            raise ValueError("Daily budget above the source cap")
        if spec.contact_required and self.contact_email is None:
            raise ValueError("Contact address required by this source")
        if self.api_key is not None and not re.fullmatch(
            r"[A-Za-z0-9_-]{8,128}", self.api_key.get_secret_value()
        ):
            raise ValueError("Malformed API key")
        if self.contact_email is not None and not re.fullmatch(
            r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}",
            self.contact_email.get_secret_value(),
        ):
            raise ValueError("Malformed contact address")
        if self.source is ScholarlySource.CROSSREF and self.api_key is not None:
            raise ValueError("Crossref takes no API key")
        if self.source is ScholarlySource.UNPAYWALL and self.api_key is not None:
            raise ValueError("Unpaywall takes no API key")
        return self


class ScholarlyClient:
    """Throttled, budgeted, back-off-aware JSON client for one API host."""

    def __init__(
        self,
        config: ScholarlyConfig,
        transport: ProtectedTransport,
        *,
        throttle: SourceThrottle | None = None,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        if type(config) is not ScholarlyConfig:
            raise FetchDenied("scholarly_config_invalid")
        self.config = config
        self.spec = SPECS[config.source]
        self._transport = transport
        self._throttle = throttle or SourceThrottle(
            config.min_interval_seconds, max_concurrent=1, clock=clock
        )
        if self._throttle.interval < config.min_interval_seconds:
            raise FetchDenied("throttle_interval_below_policy_floor")
        self._clock = clock
        self._today = today
        self._state = threading.Lock()
        self._stopped = False
        self._backoff_until: float | None = None
        self._day: date | None = None
        self.requests_today = 0
        self.requests_made = 0

    def __repr__(self) -> str:
        return f"ScholarlyClient(source={self.config.source.value!r}, stopped={self._stopped})"

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def prefix(self) -> str:
        return self.config.source.value

    def _spend(self) -> None:
        with self._state:
            day = self._today()
            if day != self._day:
                self._day, self.requests_today = day, 0
            if self.requests_today >= self.config.daily_budget:
                raise FetchDenied(f"{self.prefix}_daily_budget_exhausted")
            self.requests_today += 1
            self.requests_made += 1

    def _backoff_seconds(self, retry_after: float | None) -> float:
        floor = self._throttle.interval
        if retry_after is None or not math.isfinite(retry_after) or retry_after < floor:
            return floor
        return min(retry_after, MAX_BACKOFF_SECONDS)

    def get_json(self, url: str) -> Any:
        if self._stopped:
            raise FetchDenied(f"{self.prefix}_source_stopped")
        with self._state:
            until = self._backoff_until
        if until is not None and self._clock() < until:
            raise FetchDenied(f"{self.prefix}_backoff_active")
        safe = classify_url(url, frozenset({self.spec.host}))
        parts = urlsplit(safe.normalized)
        if "?" not in safe.normalized or not api_query(safe.host, parts.path, parts.query):
            raise FetchDenied(f"{self.prefix}_request_denied")
        with self._throttle.slot():
            if self._stopped:
                raise FetchDenied(f"{self.prefix}_source_stopped")
            self._spend()
            reply = self._transport.get(safe, Operation.SEARCH, MAX_JSON_BYTES)
        if type(reply) is not TransportReply:
            raise FetchDenied("transport_reply_invalid")
        if len(reply.body) > MAX_JSON_BYTES:
            raise FetchDenied(f"{self.prefix}_payload_too_large")
        if reply.status_code in (429, 503):
            with self._state:
                self._backoff_until = self._clock() + self._backoff_seconds(
                    reply.retry_after_seconds
                )
            raise FetchDenied(f"{self.prefix}_rate_limited")
        if reply.status_code in (401, 403):
            self._stopped = True
            raise FetchDenied(f"{self.prefix}_access_refused")
        if reply.status_code == 404:
            return None
        if reply.status_code != 200:
            raise FetchDenied(f"{self.prefix}_http_{reply.status_code}")
        if "json" not in reply.media_type.lower():
            raise FetchDenied("invalid_media_type_not_json")
        try:
            return json.loads(reply.body)
        except (ValueError, UnicodeDecodeError):
            raise FetchDenied(f"{self.prefix}_json_invalid") from None

    # ----------------------------------------------------------- identity params

    def _identity(self, key_name: str | None, contact_name: str | None) -> dict[str, str]:
        params: dict[str, str] = {}
        if key_name and self.config.api_key is not None:
            params[key_name] = self.config.api_key.get_secret_value()
        if contact_name and self.config.contact_email is not None:
            params[contact_name] = self.config.contact_email.get_secret_value()
        return params


# --------------------------------------------------------------------- records


class ScholarlyHit(BaseModel):
    """One article from any of the four APIs: identifiers and display metadata only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: ScholarlySource
    doi: str | None = Field(default=None, max_length=256)
    pmid: str | None = Field(default=None, pattern=r"^[0-9]{1,10}$")
    pmcid: str | None = Field(default=None, pattern=r"^PMC[0-9]{1,10}$")
    title: str | None = Field(default=None, max_length=2000)
    journal: str | None = Field(default=None, max_length=500)
    publication_date: str | None = Field(default=None, max_length=10)
    # Crossref only: the publisher's landing page as registered by the publisher
    # (``resource.primary.URL``), https only; never derived from the DOI.
    landing_url: str | None = Field(default=None, max_length=2048)


class OpenAccessLocation(BaseModel):
    """Unpaywall's answer for one DOI: where an open-access copy is, if anywhere."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doi: str
    is_oa: bool
    landing_url: str | None = Field(default=None, max_length=2048)
    pdf_url: str | None = Field(default=None, max_length=2048)
    host_type: str | None = Field(default=None, max_length=20)
    license: str | None = Field(default=None, max_length=100)


def _doi(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().removeprefix("https://doi.org/").removeprefix("doi:").lower()
    return cleaned if re.fullmatch(DOI_PATH, cleaned, re.IGNORECASE) else None


def _text(value: object, limit: int) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


def _https(value: object) -> str | None:
    if isinstance(value, str) and value.startswith("https://") and len(value) <= 2048:
        return value
    return None


# ---------------------------------------------------------------- connectors


class PubMed(ScholarlyClient):
    BASE = f"https://{PUBMED_HOST}/entrez/eutils/"

    def search(
        self, term: str, *, retmax: int = 20, mindate: str | None = None, maxdate: str | None = None
    ) -> list[str]:
        """PMIDs for a term, newest first."""
        if not 1 <= retmax <= 200:
            raise FetchDenied("pubmed_retmax_out_of_bounds")
        params = {"db": "pubmed", "term": term, "retmode": "json", "retmax": str(retmax)}
        params["sort"] = "pub_date"
        if mindate or maxdate:
            params |= {"datetype": "pdat", "mindate": mindate or "", "maxdate": maxdate or ""}
        params |= {"tool": TOOL} | self._identity("api_key", "email")
        data = self.get_json(self.BASE + "esearch.fcgi?" + urlencode(params))
        ids = (data or {}).get("esearchresult", {}).get("idlist", [])
        return [i for i in ids if isinstance(i, str) and re.fullmatch(r"[0-9]{1,10}", i)][:retmax]

    def summaries(self, pmids: list[str]) -> list[ScholarlyHit]:
        if not pmids:
            return []
        if len(pmids) > 200 or not all(re.fullmatch(r"[0-9]{1,10}", p) for p in pmids):
            raise FetchDenied("pubmed_ids_invalid")
        params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "json", "tool": TOOL}
        params |= self._identity("api_key", "email")
        data = self.get_json(self.BASE + "esummary.fcgi?" + urlencode(params)) or {}
        result = data.get("result", {}) if isinstance(data, dict) else {}
        hits: list[ScholarlyHit] = []
        for pmid in pmids:
            item = result.get(pmid)
            if not isinstance(item, dict):
                continue
            ids = {
                str(a.get("idtype")): str(a.get("value"))
                for a in item.get("articleids", [])
                if isinstance(a, dict)
            }
            pmc = ids.get("pmc", "")
            hits.append(
                ScholarlyHit(
                    source=ScholarlySource.PUBMED,
                    pmid=pmid,
                    doi=_doi(ids.get("doi")),
                    pmcid=pmc if re.fullmatch(r"PMC[0-9]{1,10}", pmc) else None,
                    title=_text(item.get("title"), 2000),
                    journal=_text(item.get("fulljournalname"), 500),
                    publication_date=_text(item.get("sortpubdate"), 10),
                )
            )
        return hits


class OpenAlex(ScholarlyClient):
    BASE = f"https://{OPENALEX_HOST}/works?"

    def search(
        self, query: str, *, per_page: int = 25, from_date: str | None = None
    ) -> list[ScholarlyHit]:
        if not 1 <= per_page <= 100:
            raise FetchDenied("openalex_per_page_out_of_bounds")
        filters = ["is_oa:true", "has_doi:true"]
        if from_date:
            filters.append(f"from_publication_date:{from_date}")
        params = {
            "search": query,
            "filter": ",".join(filters),
            "sort": "publication_date:desc",
            "per-page": str(per_page),
        } | self._identity("api_key", "mailto")
        data = self.get_json(self.BASE + urlencode(params, safe=":,")) or {}
        hits: list[ScholarlyHit] = []
        for work in data.get("results", []) if isinstance(data, dict) else []:
            if not isinstance(work, dict):
                continue
            raw_ids = work.get("ids")
            ids: dict[str, Any] = raw_ids if isinstance(raw_ids, dict) else {}
            pmcid = str(ids.get("pmcid") or "").rsplit("/", 1)[-1].upper()
            pmid = str(ids.get("pmid") or "").rsplit("/", 1)[-1]
            source = (
                ((work.get("primary_location") or {}).get("source") or {})
                if isinstance(work.get("primary_location"), dict)
                else {}
            )
            hits.append(
                ScholarlyHit(
                    source=ScholarlySource.OPENALEX,
                    doi=_doi(work.get("doi")),
                    pmcid=pmcid if re.fullmatch(r"PMC[0-9]{1,10}", pmcid) else None,
                    pmid=pmid if re.fullmatch(r"[0-9]{1,10}", pmid) else None,
                    title=_text(work.get("title"), 2000),
                    journal=_text(
                        source.get("display_name") if isinstance(source, dict) else None, 500
                    ),
                    publication_date=_text(work.get("publication_date"), 10),
                )
            )
        return hits


class Crossref(ScholarlyClient):
    BASE = f"https://{CROSSREF_HOST}/works"

    def work(self, doi: str) -> ScholarlyHit | None:
        cleaned = _doi(doi)
        if cleaned is None:
            raise FetchDenied("crossref_doi_invalid")
        identity = self._identity(None, "mailto")
        url = f"{self.BASE}/{cleaned}" + ("?" + urlencode(identity) if identity else "")
        data = self.get_json(url)
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, dict):
            return None
        titles = message.get("title") or []
        journals = message.get("container-title") or []
        parts = ((message.get("issued") or {}).get("date-parts") or [[None]])[0]
        published = "-".join(f"{int(p):02d}" for p in parts if isinstance(p, int)) or None
        return ScholarlyHit(
            source=ScholarlySource.CROSSREF,
            doi=_doi(message.get("DOI")) or cleaned,
            title=_text(titles[0] if titles else None, 2000),
            journal=_text(journals[0] if journals else None, 500),
            publication_date=published[:10] if published else None,
            landing_url=_https(((message.get("resource") or {}).get("primary") or {}).get("URL")),
        )


class Unpaywall(ScholarlyClient):
    BASE = f"https://{UNPAYWALL_HOST}/v2"

    def location(self, doi: str) -> OpenAccessLocation | None:
        cleaned = _doi(doi)
        if cleaned is None:
            raise FetchDenied("unpaywall_doi_invalid")
        data = self.get_json(f"{self.BASE}/{cleaned}?" + urlencode(self._identity(None, "email")))
        if not isinstance(data, dict):
            return None
        best = data.get("best_oa_location")
        best = best if isinstance(best, dict) else {}
        return OpenAccessLocation(
            doi=_doi(data.get("doi")) or cleaned,
            is_oa=data.get("is_oa") is True,
            landing_url=_https(best.get("url_for_landing_page")),
            pdf_url=_https(best.get("url_for_pdf")),
            host_type=_text(best.get("host_type"), 20),
            license=_text(best.get("license"), 100),
        )


CLIENTS: Mapping[ScholarlySource, type[ScholarlyClient]] = {
    ScholarlySource.PUBMED: PubMed,
    ScholarlySource.OPENALEX: OpenAlex,
    ScholarlySource.CROSSREF: Crossref,
    ScholarlySource.UNPAYWALL: Unpaywall,
}


def scholarly_client(config: ScholarlyConfig, transport: ProtectedTransport) -> ScholarlyClient:
    return CLIENTS[config.source](config, transport)
