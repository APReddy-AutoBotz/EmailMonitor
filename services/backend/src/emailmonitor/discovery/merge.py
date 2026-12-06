"""Merge and order discovered works across sources (WP-2.2, NR-F03/F04).

Identity, strongest first: DOI, then PMCID, then normalised title plus year. Two
records never merge when they carry different DOIs, or different PMCIDs, whatever
their titles say. The title rule needs the same year and a title long enough to be
distinctive (short titles such as "Editorial" or "Reply" never merge on title).
Groups are joined transitively, but only when the joined group stays free of a DOI
or PMCID conflict.

Ordering is newest first inside the requested year range; works without a year
are kept after dated ones only when no range is requested, otherwise reported as
excluded.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

MIN_TITLE_KEY: Final = 24


def title_key(title: str | None, year: int | None) -> str | None:
    if not title or year is None:
        return None
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"<[^>]{1,40}>", " ", text)  # inline markup such as <i>
    text = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
    return f"{year}:{text}" if len(text) >= MIN_TITLE_KEY else None


@dataclass(frozen=True)
class Identity:
    doi: str | None
    pmcid: str | None
    title: str | None
    year: int | None


def merge[T](
    items: Sequence[T], identity: Callable[[T], Identity], combine: Callable[[T, T], T]
) -> list[T]:
    """Each work once, in first-seen order; ``combine`` folds later records into earlier."""
    parent = list(range(len(items)))
    dois: list[set[str]] = [set() for _ in items]
    pmcids: list[set[str]] = [set() for _ in items]
    ids = [identity(item) for item in items]
    for i, ident in enumerate(ids):
        if ident.doi:
            dois[i].add(ident.doi.lower())
        if ident.pmcid:
            pmcids[i].add(ident.pmcid.upper())

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        doi, pmc = dois[ra] | dois[rb], pmcids[ra] | pmcids[rb]
        if len(doi) > 1 or len(pmc) > 1:
            return  # conflicting identifiers: different works
        low, high = min(ra, rb), max(ra, rb)
        parent[high] = low
        dois[low], pmcids[low] = doi, pmc

    for keyer in (
        lambda x: x.doi.lower() if x.doi else None,
        lambda x: x.pmcid.upper() if x.pmcid else None,
        lambda x: title_key(x.title, x.year),
    ):
        seen: dict[str, int] = {}
        for i, ident in enumerate(ids):
            key = keyer(ident)
            if key is None:
                continue
            if key in seen:
                join(seen[key], i)
            else:
                seen[key] = i
    merged: dict[int, T] = {}
    for i, item in enumerate(items):
        root = find(i)
        merged[root] = combine(merged[root], item) if root in merged else item
    return [merged[r] for r in sorted(merged)]


def newest_first[T](
    items: Sequence[T],
    year: Callable[[T], int | None],
    from_year: int | None = None,
    until_year: int | None = None,
) -> tuple[list[T], list[T]]:
    """``(kept, excluded)``: kept newest first (stable within a year)."""
    ranged = from_year is not None or until_year is not None
    kept: list[T] = []
    undated: list[T] = []
    excluded: list[T] = []
    for item in items:
        value = year(item)
        if value is None:
            (excluded if ranged else undated).append(item)
        elif (from_year is not None and value < from_year) or (
            until_year is not None and value > until_year
        ):
            excluded.append(item)
        else:
            kept.append(item)
    kept.sort(key=lambda item: -(year(item) or 0))
    return kept + undated, excluded
