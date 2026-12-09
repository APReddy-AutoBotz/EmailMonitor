# 98 — Landing-page step in live jobs: design (WP-2.3)

**Status:** approved by the owner on 2026-12-09 with the recommended choices L2–L4. L1 answered the same day: the owner created a dedicated operator mailbox, kept as a secret on the owner's PC and never committed, and chose the product name AuthorRelay for the User-Agent and the PubMed `tool` value. Work packages 1 to 4 are implemented (PRs #114, #116, #117 and the associations PR); 5, the owner live run, is not. It builds on [document 96](96-production-service-profile-design.md) section 7 (how live Europe PMC entered the durable path), the publisher host policy (WP-2.4, PR #90; per-tenant approvals in migration `0032_publisher_host_approvals`, PR #110), the publisher page gateway (PR #111) and the Crossref landing-page step (PR #112). Requirements: NR-F05 and NR-F06 ([document 93](93-revised-scope-and-requirements.md)).

## 1. Goal

In a live Europe PMC job, when an article's JATS full text gives no corresponding-author address with evidence, the worker runs the landing-page step:

1. It reads the DOI from the retained JATS observation.
2. It asks Crossref for the publisher-registered page link (one request; `api.crossref.org`, owner decision 2026-12-09).
3. It fetches that page only if the host is approved for the tenant and on the proxy allow list.
4. It parses the page and records any contact with evidence for the same article.

The XLSX then shows the contact with its evidence URL, which is the landing page.

## 2. What blocks it today (verified in code)

| Guard | Where | Effect |
|---|---|---|
| One observation per article and job | `article_observations` primary key `(organization_id, job_id, article_url)` | The page can't be stored as a second observation for the same article. |
| Exact-URL and digest fence | `guard_article_observation`, `live_open_access_document` (0029) | Only the Europe PMC full-text URL with its fetch-time digest is admitted. |
| Association derivation | `associations.derive` | Derives only from the JATS observation's candidates. |
| Live policy | approved live policy for `europe-pmc-live` | Names `www.ebi.ac.uk` only. |

## 3. Proposed design

### 3.1 Storage: a supplementary page record, not a second article

Add a table `article_page_observations` keyed by `(organization_id, job_id, article_url)`, the same key as the JATS observation it supplements, with a foreign key to it. Columns:

- `page_url` (https; host in `publisher_host_approvals` with state `approved` for that tenant at insert time);
- `page_digest`: SHA-256 of the exact bytes, taken in the worker;
- `crossref_doi`;
- `observation`: the `PageObservation` with excerpts only, bounded like the JATS record;
- `outcome`: `ok`, `refused:*`, `stopped:*`, `http_*` or `unparsed:*`. A row is written for refusals too, so the report can say why there is no contact.

A guard trigger repeats these checks:

- the live tenant row and the approved live policy;
- the job's source is `europe-pmc-live`;
- the host is approved for the tenant;
- the JATS observation exists;
- the observation has no addresses outside its excerpts.

Retention follows the live policy's `excerpt_days`. Raw page bytes are never stored, matching `raw_hours: 0`.

### 3.2 Worker flow (`progress/live.py`, article branch)

After `isolated_live` commits the JATS record and before `associations.derive`:

- If the JATS observation has a corresponding address with evidence, nothing changes. The ladder stops there and makes no extra request.
- Otherwise, the step runs only when all of these hold: a DOI is present, the process is configured with an operator contact (D4), and the tenant has at least one fetchable host.
- It runs `landing_link`, then `landing_page_step` once, and commits the page record.
- The step runs inside the same lease and attempt budget. Today the live attempt is 120 s; this adds at most one Crossref request and two page requests (robots.txt and the page). The budget needs a new line: Crossref deadline 20 s and page deadline 30 s. The lease rises to 180 s, checked at import like today.
- Per-host pace (at least 2 s, `Crawl-delay` honoured, PLOS 30 s) is held by one shared `PublisherHostPolicy` per worker process and tenant. A host that is stopped stays stopped for the rest of the run.

### 3.3 Parsing

`parse_citation_page` runs in the worker process today. HTML from a publisher is untrusted input, so it should run in the network-none parser sandbox, as JATS and PDF already do. That needs a `page` mode in the parser worker, with its file added to the parser image list (as with `api_grammar.py` in #109).

### 3.4 Associations and export

- `associations.derive` reads the page record as a second evidence source for the same article. A page contact becomes `corresponding` only under the ladder's rules (`from_page`). An address that also appears unconfirmed in JATS keeps the JATS link.
- The export adds an `evidence_source` column: `jats` or `landing_page`. The evidence URL is the page URL. As built (WP4): the columns "Evidence source" ("Landing page" or "Article") and "Evidence URL" appear only in exports that contain a landing-page contact, so earlier export layouts are unchanged.

## 4. Decisions needed

| Id | Question | Recommendation |
|---|---|---|
| L1 | Operator contact for Crossref and the publisher User-Agent (D4) | You choose the address; it is set as a secret, never committed. |
| L2 | Lease 120 → 180 s for live attempts that run the step | Yes. Only articles without a JATS contact pay for it. |
| L3 | Page parsing in the sandbox (3.3) before the first live run | Yes. A first live run can wait for it. |
| L4 | First live run: one job of 5 articles on your PC, a host approved for the tenant | Yes, counts only, as with Europe PMC. |

## 5. Work packages (one PR each)

1. Migration `0033_article_page_observations` with guard and two-tenant tests.
2. Parser sandbox `page` mode.
3. Worker flow and budget, with two-tenant durable tests through a fake proxy.
4. Associations and export column.
5. Owner live run (L4).
