"""Landing-page record for one live article (WP-2.3, document 98 work package 1).

Writes one ``article_page_observations`` row next to the article's live JATS
observation (migration ``0033_article_page_observations``). The database guard
repeats every rule: parent live observation in the caller's tenant, live source
still enabled, page host approved for the tenant, current execution item while the
job runs, privacy and excerpt rules, and each address inside its evidence excerpt.
Nothing here fetches; the worker flow (work package 3) supplies the outcome.
"""

from __future__ import annotations

import json
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from emailmonitor.extraction.citation_meta import PageObservation
from emailmonitor.organizations.roles import Capability
from emailmonitor.progress.service import Progress

OUTCOME = re.compile(r"^(ok|(refused|stopped|unparsed):[a-z0-9_]{1,64}|http_[0-9]{3})$")


class PageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    page_url: str = Field(max_length=2048, pattern=r"^https://[a-z0-9.-]+/[!-~]*$")
    crossref_doi: str = Field(pattern=r"^10\.[0-9]{4,9}/[!-~]{1,200}$")
    outcome: str = Field(max_length=80)
    page_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    observation: PageObservation | None = None

    @model_validator(mode="after")
    def consistent(self) -> PageRecord:
        if not OUTCOME.fullmatch(self.outcome) or "#" in self.page_url:
            raise ValueError("Bounded page outcome and fragment-free URL required")
        ok = self.outcome == "ok"
        if ok != (self.page_digest is not None) or ok != (self.observation is not None):
            raise ValueError("Only an ok record carries a digest and an observation")
        if self.observation is not None and (
            self.observation.page_url != self.page_url
            or self.observation.content_digest != self.page_digest
        ):
            raise ValueError("Observation must describe this page and digest")
        return self


PageState = Literal["recorded"]


def commit_page(
    progress: Progress, org: UUID, job: UUID, article_url: str, record: PageRecord
) -> PageState:
    """Insert the page record for ``article_url`` (insert-only; a second one is refused)."""
    observation = {} if record.observation is None else record.observation.model_dump(mode="json")
    with progress.discovery._tenant(org, Capability.ACQUIRE_SOURCE) as (connection, _):
        connection.execute(
            text("""
INSERT INTO emailmonitor.article_page_observations
(organization_id,job_id,article_url,page_url,crossref_doi,page_digest,outcome,observation)
VALUES(:org,:job,:article,:page,:doi,:digest,:outcome,CAST(:observation AS jsonb))
"""),
            {
                "org": org,
                "job": job,
                "article": article_url,
                "page": record.page_url,
                "doi": record.crossref_doi,
                "digest": record.page_digest,
                "outcome": record.outcome,
                "observation": json.dumps(observation),
            },
        )
    return "recorded"


def read_pages(progress: Progress, org: UUID, job: UUID) -> list[dict[str, object]]:
    with progress.discovery._tenant(org, Capability.READ_ORGANIZATION) as (connection, _):
        return [
            dict(row)
            for row in connection.execute(
                text("""
SELECT article_url,page_url,crossref_doi,page_digest,outcome,observation,expires_at
FROM emailmonitor.article_page_observations
WHERE organization_id=:org AND job_id=:job ORDER BY article_url
"""),
                {"org": org, "job": job},
            ).mappings()
        ]
