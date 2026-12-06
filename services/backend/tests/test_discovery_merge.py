"""WP-2.2 (NR-F03/F04): merge across sources and order newest first. Synthetic records."""

from __future__ import annotations

from dataclasses import dataclass, replace

from emailmonitor.discovery.merge import Identity, merge, newest_first, title_key


@dataclass(frozen=True)
class Rec:
    source: str
    doi: str | None
    pmcid: str | None
    title: str | None
    year: int | None
    found_in: tuple[str, ...] = ()


def ident(r: Rec) -> Identity:
    return Identity(r.doi, r.pmcid, r.title, r.year)


def combine(a: Rec, b: Rec) -> Rec:
    return replace(
        a,
        doi=a.doi or b.doi,
        pmcid=a.pmcid or b.pmcid,
        title=a.title or b.title,
        year=a.year or b.year,
        found_in=a.found_in + tuple(s for s in (b.source,) if s not in a.found_in),
    )


def rec(
    source: str, doi: str | None, pmcid: str | None, title: str | None, year: int | None
) -> Rec:
    return Rec(source, doi, pmcid, title, year, (source,))


T1 = "Synthetic cardiac outcomes after early intervention: a cohort study"
T2 = "Soil microbiome shifts under synthetic irrigation regimes"
T3 = "Catalyst stability in synthetic flow reactors over long runs"
T4 = "Bridge fatigue modelling with synthetic sensor streams"

# Overlapping multi-source fixture: 9 records, 5 distinct works.
FIXTURE = [
    rec("europe-pmc", "10.5555/syn.1", "PMC1000001", T1, 2025),
    rec("openalex", "10.5555/SYN.1", None, T1.upper(), 2025),  # same DOI, other case
    rec("crossref", None, "PMC1000001", None, None),  # same PMCID only
    rec("europe-pmc", None, "PMC1000002", T2, 2024),
    rec("openalex", "10.5555/syn.2", None, T2 + ".", 2024),  # title + year only
    rec("crossref", "10.5555/syn.2", None, T2, 2024),  # joins via DOI to the line above
    rec("openalex", "10.5555/syn.3", None, T3, 2026),
    rec("crossref", None, None, T4, 2023),
    rec("europe-pmc", None, None, "Editorial", 2026),
]


def test_overlapping_sources_yield_each_work_once() -> None:
    works = merge(FIXTURE, ident, combine)
    assert len(works) == 5
    first = works[0]
    assert (first.doi, first.pmcid) == ("10.5555/syn.1", "PMC1000001")
    assert first.found_in == ("europe-pmc", "openalex", "crossref")
    second = works[1]
    assert (second.doi, second.pmcid) == ("10.5555/syn.2", "PMC1000002")
    assert second.found_in == ("europe-pmc", "openalex", "crossref")


def test_newest_first_inside_the_date_range() -> None:
    works = merge(FIXTURE, ident, combine)
    kept, excluded = newest_first(works, lambda r: r.year)
    assert [r.year for r in kept] == [2026, 2026, 2025, 2024, 2023]
    assert [r.title for r in kept[:2]] == [T3, "Editorial"]  # stable within a year
    kept, excluded = newest_first(works, lambda r: r.year, from_year=2024, until_year=2025)
    assert [r.year for r in kept] == [2025, 2024]
    assert sorted(r.year or 0 for r in excluded) == [2023, 2026, 2026]


def test_undated_works_are_excluded_from_a_range_and_last_otherwise() -> None:
    items = [rec("x", None, None, T1, None), rec("x", None, None, T2, 2024)]
    kept, excluded = newest_first(items, lambda r: r.year)
    assert [r.title for r in kept] == [T2, T1] and excluded == []
    kept, excluded = newest_first(items, lambda r: r.year, from_year=2020)
    assert [r.title for r in kept] == [T2] and [r.title for r in excluded] == [T1]


def test_conflicting_identifiers_never_merge_on_title() -> None:
    items = [
        rec("a", "10.5555/syn.a", None, T1, 2025),
        rec("b", "10.5555/syn.b", None, T1, 2025),  # same title, different DOI
        rec("c", None, "PMC1", T2, 2024),
        rec("d", None, "PMC2", T2, 2024),  # same title, different PMCID
        rec("e", None, None, T3, 2025),
        rec("f", None, None, T3, 2026),  # same title, different year
    ]
    assert len(merge(items, ident, combine)) == 6


def test_transitive_join_is_refused_when_it_would_hold_two_dois() -> None:
    items = [
        rec("a", "10.5555/syn.a", "PMC9", None, None),
        rec("b", "10.5555/syn.b", None, T1, 2025),
        rec("c", None, "PMC9", T1, 2025),  # PMCID joins a; title would join b
    ]
    works = merge(items, ident, combine)
    assert len(works) == 2
    assert {w.doi for w in works} == {"10.5555/syn.a", "10.5555/syn.b"}


def test_title_key_normalisation_and_short_titles() -> None:
    assert title_key("Synthétic <i>cardiac</i> outcomes — after early intervention!", 2025) == (
        title_key("synthetic cardiac outcomes after early intervention", 2025)
    )
    assert title_key("Editorial", 2026) is None
    assert title_key("Reply to the comment", 2026) is None
    assert title_key(T1, None) is None and title_key(None, 2025) is None
