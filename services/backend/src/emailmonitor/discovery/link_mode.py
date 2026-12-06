"""Link mode (WP-2.5, NR-F02): classify a pasted URL and expand listing pages.

Pure functions over a URL and, where given, page bytes that were already fetched
through the publisher host policy (WP-2.4). Nothing here fetches.

* ``classify_link`` labels a URL ``article``, ``issue_toc``, ``search_page`` or
  ``pdf``. A host the tenant has not approved is never classified further: the
  answer is ``request_approval``, and the URL is not fetched.
* ``expand_listing`` reads an issue or search page and returns same-host article
  and PDF links (exact host, https, de-duplicated, in page order) up to a cap.
  Links to other hosts are counted, never followed. Page text is data.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final, Literal
from urllib.parse import parse_qsl, urldefrag, urljoin, urlsplit

LinkKind = Literal["article", "issue_toc", "search_page", "pdf", "request_approval", "unsupported"]
DEFAULT_CAP: Final = 50
MAX_CAP: Final = 200
MAX_PAGE_BYTES: Final = 2 * 1024 * 1024
MAX_URL: Final = 2048

PDF_PATH: Final = re.compile(r"(\.pdf$|/pdf/|/pdfdirect/|/epdf/|/content/pdf/)", re.I)
ISSUE_PATH: Final = re.compile(
    r"(/issue[s]?/|/toc/|/current-issue|/currentissue|/volume[s]?/\d+/issue|/vol\d+/iss\d+|/issue$|/archive/\d{4})",
    re.I,
)
SEARCH_PATH: Final = re.compile(r"(/search|/results|/find)(/|$|\?)", re.I)
SEARCH_KEYS: Final = frozenset({"q", "query", "search", "term", "keywords", "searchtext", "text"})
ARTICLE_PATH: Final = re.compile(
    r"(/doi/(abs/|full/)?10\.\d{4,9}/|/articles?/|/content/\d|/abstract/|/fulltext/|/full/|/article\?id=|/j/[^/]+/a/)",
    re.I,
)


@dataclass(frozen=True)
class LinkPlan:
    kind: LinkKind
    url: str
    host: str | None
    reason: str


@dataclass
class Expansion:
    links: list[str] = field(default_factory=list)
    off_host: int = 0
    skipped: int = 0
    capped: bool = False


def _shape(url: str) -> tuple[str, str] | None:
    if len(url) > MAX_URL:
        return None
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.port not in (None, 443):
        return None
    return host, parts.path or "/"


def _meta_article(html: bytes) -> bool:
    sample = html[:MAX_PAGE_BYTES].decode("utf-8", errors="replace").lower()
    return 'name="citation_title"' in sample or "name='citation_title'" in sample


def classify_link(url: str, approved: Callable[[str], bool], page: bytes | None = None) -> LinkPlan:
    shape = _shape(url)
    if shape is None:
        return LinkPlan("unsupported", url, None, "https_exact_host_required")
    host, path = shape
    if not approved(host):
        return LinkPlan("request_approval", url, host, "host_not_approved_for_tenant")
    query = {k.lower() for k, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)}
    if PDF_PATH.search(path):
        return LinkPlan("pdf", url, host, "pdf_path")
    if SEARCH_PATH.search(path) or (query & SEARCH_KEYS):
        return LinkPlan("search_page", url, host, "search_path_or_query")
    if ISSUE_PATH.search(path):
        return LinkPlan("issue_toc", url, host, "issue_path")
    if ARTICLE_PATH.search(path + ("?" + urlsplit(url).query if urlsplit(url).query else "")):
        return LinkPlan("article", url, host, "article_path")
    if page is not None and _meta_article(page):
        return LinkPlan("article", url, host, "citation_meta")
    return LinkPlan("unsupported", url, host, "unrecognised_page")


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            for name, value in attrs:
                if name == "href" and value:
                    self.hrefs.append(value.strip())


def expand_listing(page_url: str, page: bytes, cap: int = DEFAULT_CAP) -> Expansion:
    if not 1 <= cap <= MAX_CAP:
        raise ValueError("Expansion cap out of range")
    shape = _shape(page_url)
    if shape is None:
        raise ValueError("Listing page must be an https URL on an exact host")
    host = shape[0]
    parser = _Anchors()
    parser.feed(page[:MAX_PAGE_BYTES].decode("utf-8", errors="replace"))
    parser.close()
    result = Expansion()
    seen: set[str] = {urldefrag(page_url)[0]}
    for href in parser.hrefs:
        if href.lower().startswith(("javascript:", "mailto:", "data:", "tel:", "#")):
            result.skipped += 1
            continue
        target = urldefrag(urljoin(page_url, href))[0]
        target_shape = _shape(target)
        if target_shape is None:
            result.skipped += 1
            continue
        if target_shape[0] != host:
            result.off_host += 1
            continue
        if target in seen:
            continue
        seen.add(target)
        kind = classify_link(target, lambda h: h == host).kind
        if kind not in ("article", "pdf"):
            result.skipped += 1
            continue
        if len(result.links) >= cap:
            result.capped = True
            break
        result.links.append(target)
    return result
