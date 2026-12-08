"""Typed query grammars for the WP-2.1 scholarly APIs (PubMed, OpenAlex, Crossref,
Unpaywall).

``classify_url`` refuses every query string except a typed grammar. This module is
that grammar for the four documented APIs: an exact host, an exact path shape, a
closed set of parameter names, each at most once, and a value pattern per name.
Anything else is refused. It is request syntax only, never source permission: a
host still has to be in the transport's allowed hosts and in the egress proxy's
allowlist, which the owner approves (CLAUDE.md rule 4).
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl

PUBMED_HOST = "eutils.ncbi.nlm.nih.gov"
OPENALEX_HOST = "api.openalex.org"
CROSSREF_HOST = "api.crossref.org"
UNPAYWALL_HOST = "api.unpaywall.org"
API_HOSTS = frozenset({PUBMED_HOST, OPENALEX_HOST, CROSSREF_HOST, UNPAYWALL_HOST})

# A DOI that needs no percent-encoding in a path (the classifier refuses "%" there).
DOI_PATH = r"10\.[0-9]{4,9}/[A-Za-z0-9._;()/:-]{1,200}"
_TEXT = re.compile(r"[\w .,'()+:/*\"\[\]-]{1,500}", re.UNICODE)
_DATE = re.compile(r"[0-9]{4}(?:/[0-9]{2}(?:/[0-9]{2})?)?")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")
_KEY = re.compile(r"[A-Za-z0-9_-]{8,128}")
_INT = re.compile(r"[0-9]{1,6}")
_CURSOR = re.compile(r"[A-Za-z0-9*+/=_.-]{1,400}")
_IDS = re.compile(r"[0-9]{1,10}(?:,[0-9]{1,10}){0,199}")
_TOOL = re.compile(r"[A-Za-z0-9_-]{1,40}")
_OPENALEX_FILTER = re.compile(
    r"(?:(?:is_oa:true|has_doi:true|type:article"
    r"|from_publication_date:[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|to_publication_date:[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|primary_location\.source\.issn:[0-9]{4}-[0-9]{3}[0-9X])"
    r"(?:,|$)){1,6}"
)
_CROSSREF_FILTER = re.compile(
    r"(?:(?:has-full-text:true|type:journal-article"
    r"|from-pub-date:[0-9]{4}-[0-9]{2}-[0-9]{2}|until-pub-date:[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|issn:[0-9]{4}-[0-9]{3}[0-9X])(?:,|$)){1,5}"
)

Grammar = dict[str, re.Pattern[str]]

PUBMED_ESEARCH: Grammar = {
    "db": re.compile(r"pubmed"),
    "term": _TEXT,
    "retmode": re.compile(r"json"),
    "retmax": _INT,
    "retstart": _INT,
    "sort": re.compile(r"pub_date|relevance"),
    "datetype": re.compile(r"pdat"),
    "mindate": _DATE,
    "maxdate": _DATE,
    "api_key": _KEY,
    "tool": _TOOL,
    "email": _EMAIL,
}
PUBMED_ESUMMARY: Grammar = {
    "db": re.compile(r"pubmed"),
    "id": _IDS,
    "retmode": re.compile(r"json"),
    "api_key": _KEY,
    "tool": _TOOL,
    "email": _EMAIL,
}
OPENALEX_WORKS: Grammar = {
    "search": _TEXT,
    "filter": _OPENALEX_FILTER,
    "sort": re.compile(r"publication_date:desc|relevance_score:desc"),
    "per-page": _INT,
    "cursor": _CURSOR,
    "api_key": _KEY,
    "mailto": _EMAIL,
}
CROSSREF_WORKS: Grammar = {
    "query.bibliographic": _TEXT,
    "filter": _CROSSREF_FILTER,
    "sort": re.compile(r"published"),
    "order": re.compile(r"desc"),
    "rows": _INT,
    "cursor": _CURSOR,
    "mailto": _EMAIL,
}
CROSSREF_WORK: Grammar = {"mailto": _EMAIL}
UNPAYWALL_WORK: Grammar = {"email": _EMAIL}

REQUIRED: dict[int, frozenset[str]] = {
    id(PUBMED_ESEARCH): frozenset({"db", "term", "retmode"}),
    id(PUBMED_ESUMMARY): frozenset({"db", "id", "retmode"}),
    id(OPENALEX_WORKS): frozenset({"search"}),
    id(CROSSREF_WORKS): frozenset({"query.bibliographic"}),
    id(CROSSREF_WORK): frozenset(),
    id(UNPAYWALL_WORK): frozenset({"email"}),
}


def grammar_for(host: str, path: str) -> Grammar | None:
    if host == PUBMED_HOST:
        return {
            "/entrez/eutils/esearch.fcgi": PUBMED_ESEARCH,
            "/entrez/eutils/esummary.fcgi": PUBMED_ESUMMARY,
        }.get(path)
    if host == OPENALEX_HOST:
        return OPENALEX_WORKS if path == "/works" else None
    if host == CROSSREF_HOST:
        if path == "/works":
            return CROSSREF_WORKS
        return CROSSREF_WORK if re.fullmatch(r"/works/" + DOI_PATH, path) else None
    if host == UNPAYWALL_HOST:
        return UNPAYWALL_WORK if re.fullmatch(r"/v2/" + DOI_PATH, path) else None
    return None


def api_query(host: str, path: str, query: str) -> bool:
    """True only for an exact typed query of one of the four APIs."""
    grammar = grammar_for(host, path)
    if grammar is None or not query or len(query) > 1800:
        return False
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    names = [name for name, _ in pairs]
    if len(set(names)) != len(names) or not REQUIRED[id(grammar)] <= set(names):
        return False
    return all(
        name in grammar and grammar[name].fullmatch(value) is not None for name, value in pairs
    )
