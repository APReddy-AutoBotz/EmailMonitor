# 97. Starter list of open-access publisher hosts (decision D2, WP-2.4)

Status: **decided by the owner on 2026-12-06 (D2, [document 19](19-risks-decisions-and-assumptions.md))**; see "Decision D2" below. The research notes that follow are the 2026-12-05 desk research the decision was based on. Fetched 2026-12-05 with a generic web-fetch tool. That tool identifies itself as an AI agent, so some 403s may reflect blocks on AI agents and may not apply to the EmailMonitor fetcher. Every approved host still has its robots.txt checked through the egress proxy, with the production User-Agent, before it is used.

Limits of method: the fetch tool returns rendered text rather than raw HTML, so I could not confirm `<meta name="citation_author_email">` or `citation_pdf_url` on any host. Each example check covers one article page. No personal data was recorded.

## Decision D2 (owner, 2026-12-06)

| Decision | Hosts |
|---|---|
| Approved | `bg.copernicus.org`, `www.beilstein-journals.org`, `www.scielo.br`, `journals.plos.org` (Crawl-delay 30 honoured) |
| Conditional: enabled only if robots.txt fetches cleanly through the proxy with our User-Agent and one test article page loads; otherwise left off and logged | `www.mdpi.com`, `peerj.com` |
| Official API instead of pages | Springer Nature OA API (owner supplies the key) for BMC / nature.com content; eLife API (`api.elifesciences.org`) |
| Not approved | `www.cureus.com`, `www.frontiersin.org`, `ieeexplore.ieee.org`, `pubs.rsc.org`, `pubs.acs.org` |
| Waiting (legal review) | `bmjopen.bmj.com` |

- Hosts that block only named AI agents: the `*` rules apply with the honest EmailMonitor User-Agent; an official API is preferred where one exists.
- A redirect to `idp.nature.com`, or to any identity or login page, is a stop rule: the host is stopped with no retry (`identity_redirect`).
- Live verification on approved hosts: at most 30 requests per host, counts-only report.

## Summary

| # | Host | Publisher | Fields | robots.txt (generic `*`) on articles / PDFs | TDM / terms | API | Recommendation |
|---|---|---|---|---|---|---|---|
| 1 | journals.plos.org | PLOS | Medicine (+ multi) | Allowed; Crawl-delay 30 | Open: mining and reuse allowed; CC BY | PLOS Search API (Solr), key required; allofplos corpus | Candidate |
| 2 | bmcmedicine.biomedcentral.com → link.springer.com | Springer Nature (BMC) | Medicine | Host 301s to link.springer.com; `/article/` allowed, some `/content/pdf/` blocked; AI bots blocked | TDM allowed for OA; direct downloads limited to about 1 request/s | Springer Nature OA API (150 requests/min, key) | Candidate with conditions |
| 3 | bmjopen.bmj.com | BMJ | Medicine | Allowed; Crawl-delay 7 | Allowed for OA under the article's CC licence (mostly CC BY-NC); output may quote at most 200 characters | None found | Candidate with conditions |
| 4 | elifesciences.org | eLife | Medicine / life sciences | Articles allowed; `/download/` disallowed; Crawl-delay 10 | CC BY; terms silent on TDM | api.elifesciences.org (public) | Candidate with conditions (API only) |
| 5 | www.cureus.com | Cureus (Springer Nature) | Medicine | `/articles/` allowed for `*`, blocked for ClaudeBot/GPTBot and similar | 2025 terms prohibit AI/data-mining use | None | Not recommended |
| 6 | www.mdpi.com | MDPI | Engineering, agriculture, chemistry | **Fetch failed (403)** | llms.txt reported permissive, crawl delay 2 s (secondary source) | OAI-PMH (reported) | Candidate with conditions |
| 7 | www.frontiersin.org | Frontiers | Agriculture (Plant Sci.), engineering, medicine | Allowed (`Allow: /`); no Crawl-delay | CC BY, **but terms ban automated collection, scraping and crawling** | None found | Not recommended without written permission |
| 8 | peerj.com | PeerJ (Taylor & Francis) | Medicine, CS / engineering, chemistry | Allowed; Crawl-delay 2 | CC BY; no TDM page found | None found | Candidate with conditions |
| 9 | ieeexplore.ieee.org | IEEE | Engineering | **Fetch failed (HTTP 418)** | Robotic crawling barred; TDM goes through the API | IEEE Xplore API (key) | Not recommended |
| 10 | bg.copernicus.org (and other *.copernicus.org) | Copernicus / EGU | Agriculture / earth sciences | No rules (all allowed); no Crawl-delay | CC BY 4.0 | OAI-PMH with full-text XML | Candidate |
| 11 | www.scielo.br | SciELO Brazil | Agriculture, medicine | Allowed except `/admin` | CC BY 4.0 badge; varies by journal | OAI-PMH | Candidate |
| 12 | pubs.rsc.org | Royal Society of Chemistry | Chemistry | **Fetch failed (403)** | TDM rights reserved (DSM Art. 4); RSC must be contacted first | Licensed TDM service | Not recommended |
| 13 | www.beilstein-journals.org | Beilstein-Institut | Chemistry, nanotech / engineering | Allowed; only `/bps/` and keyword search disallowed | Beilstein OA Licence 1.2 (equivalent to CC BY 4.0) | None found (articles in PMC) | Candidate |
| 14 | pubs.acs.org | American Chemical Society | Chemistry | `/doi/` not disallowed; GPTBot and Meta agents blocked | TDM is a paid service; no warehousing except OA | Paid TDM licence | Not recommended for the first wave |
| 15 | www.nature.com | Springer Nature (Sci. Rep., Nat. Commun.) | Multi: engineering, chemistry, medicine | `/articles/` allowed (except `*.ris`); AI bots blocked | Springer Nature TDM policy, about 1 request/s; Sci Rep / Nat Commun are CC BY | Springer Nature OA API | Candidate with conditions |

Field coverage: medicine (1, 2, 3, 4, 8, 11), engineering (6, 8, 13, 15, plus Frontiers and IEEE, which are not recommended), agriculture (6, 10, 11, plus Frontiers), chemistry (6, 13, 15, plus RSC and ACS). Of the hosts marked candidate or candidate-with-conditions, each field has at least two.

## How the WP-2.4 policy would treat these hosts

- `fetching/publisher_policy.py` admits a URL only for a host approved for that tenant (owner or admin), listed in the egress proxy allow list, not stopped, and allowed by robots.txt for the product token `EmailMonitor`. The interval is 2 s or the host's `Crawl-delay`, whichever is longer (PLOS 30 s, eLife 10 s, BMJ 7 s, PeerJ 2 s).
- robots.txt answering 401/403/5xx means disallow all, so MDPI, IEEE and RSC as fetched today would be refused until robots.txt fetches cleanly.
- 401/403, a second 429 and challenge pages (eLife "Client Challenge", Cloudflare, reCAPTCHA/hCaptcha) stop the host with no retry. A redirect to idp.nature.com or any identity/login page stops the host (D2).
- Several hosts block named AI agents (ClaudeBot, GPTBot, CCBot) but not `*`. EmailMonitor is not an AI training crawler and its token is not in those groups, so the `*` rules apply mechanically. D2: the `*` rules apply with the honest User-Agent; an official API is preferred where one exists.
- None of these hosts is in `deploy/compose/egress-proxy/allowlist.txt`; adding one needs the owner's approval in the conversation.

---

## 1. journals.plos.org (PLOS)
- **robots.txt** (fetched 2026-12-05): one `User-agent: *` group. `Crawl-delay: 30`, `Disallow: */search`, `Disallow: */user`. Article pages (`/<journal>/article?id=`) and printable PDF links (`/article/file?...type=printable`) are not disallowed. No AI-specific groups.
- **TDM/terms**: the plos.org TDM page returned 403 to the fetcher. Search snippets and the PLOS API site say anyone may mine and reuse articles. The content is CC BY.
- **API**: the PLOS Search API (Solr) at api.plos.org needs a key. Library guides report limits of 10 requests/min, 300/hour and 7,200/day. A full JATS XML corpus is available (allofplos).
- **Emails**: the example page (single author) showed no email in rendered text. The corresponding-author email may sit in the author pop-up; not verified.
- **Risk**: the 30 s crawl delay makes it slow. The TDM page blocked the fetcher.
- **Recommendation: Candidate.** Robots and licence are clear. The throttle must be at least 30 s.
- Sources: https://journals.plos.org/robots.txt ; https://api.plos.org/text-and-data-mining.html ; https://plos.org/text-and-data-mining/ (403)

## 2. bmcmedicine.biomedcentral.com (BMC, Springer Nature)
- **robots.txt**: `/robots.txt` and the homepage both **301 to link.springer.com** (homepage goes to `/journal/12916`). On link.springer.com the `*` group starts with `Disallow: /` and then adds `Allow: /article/`, `Allow: /content/`, `Allow: /journal*`. Some `/content/pdf/bbm*`/`bfm*` paths are disallowed. There is no Crawl-delay. ClaudeBot, GPTBot, CCBot, Google-Extended and others get `Disallow: /`.
- **TDM/terms**: the Springer Nature TDM page says direct downloads are limited to about 1 request/s. The OA API allows 150 requests/min and needs a key from datasolutions.springernature.com. BMC content is CC BY.
- **Emails**: not checked (the cross-host redirect was not followed).
- **Risk**: the approved host would in practice be link.springer.com, which also serves paywalled content.
- **Recommendation: Candidate with conditions.** Approve link.springer.com only for 10.1186 (BMC) DOIs, or use the OA API instead.
- Sources: https://link.springer.com/robots.txt ; https://www.springernature.com/gp/researchers/text-and-data-mining

## 3. bmjopen.bmj.com (BMJ)
- **robots.txt**: one `*` group. `Crawl-delay: 7`. Disallowed: `/search/`, `/admin/`, Drupal internals, and login/register pages. `/content/` article and PDF paths are not disallowed. No AI groups.
- **TDM/terms**: the BMJ Group TDM policy (updated 2026) allows mining of OA content under the article's CC licence. The default is CC BY-NC; CC BY applies only where a funder requires it. TDM output may not reproduce more than 200 characters of original text. Mining non-OA content for AI is restricted.
- **API**: none found.
- **Emails**: the example article returned **403** to the fetcher.
- **Risk**: a 403 on article pages would trigger the stop rule. The NC licence may matter for a commercial tool; legal review needed.
- **Recommendation: Candidate with conditions.** Approve only after one test fetch through the proxy succeeds and the NC question is resolved.
- Sources: https://bmjopen.bmj.com/robots.txt ; https://bmjgroup.com/text-and-data-mining-tdm-policy/

## 4. elifesciences.org (eLife)
- **robots.txt**: `*` group. `Disallow: /search`, `Disallow: /download/`, `Crawl-delay: 10`. The `/download/` disallow covers PDF downloads. Amazonbot gets `Disallow: /`.
- **TDM/terms**: articles are CC BY. The terms do not mention scraping or TDM, and eLife may restrict access at any time.
- **API**: api.elifesciences.org is public and documented at developers.elifesciences.org. A bulk XML corpus is on GitHub.
- **Emails**: the example article returned a **"Client Challenge" page**, so no content was read.
- **Risk**: challenge pages on landing pages, and PDFs disallowed by robots.
- **Recommendation: Candidate with conditions.** Use the official API only, not landing pages or PDFs.
- Sources: https://elifesciences.org/robots.txt ; https://elifesciences.org/terms ; https://elifesciences.org/inside-elife/6933fe8e/resources-for-developers

## 5. www.cureus.com (Cureus)
- **robots.txt**: the `*` group allows `/articles/` except some endpoints (`/search`, `/people`, similar/suggested articles). AI training agents (ClaudeBot, anthropic-ai, GPTBot, CCBot and others) also get `Disallow: /articles/`. AI search agents get `Crawl-delay: 8`.
- **TDM/terms**: the terms page returned **403**. Press coverage from September 2025 says the terms now prohibit use of site content by AI, including data mining and scraping. Article licence is CC BY, though some pages mention CC BY-NC or CC0.
- **Recommendation: Not recommended.** The terms explicitly prohibit mining.
- Sources: https://www.cureus.com/robots.txt ; https://www.cureus.com/terms_of_use (403) ; https://www.prnewswire.com/news-releases/cureus-updates-terms--conditions-to-prohibit-ai-use-302546472.html

## 6. www.mdpi.com (MDPI)
- **robots.txt**: **fetch failed, HTTP 403**. `/llms.txt` also returned 403.
- **TDM/terms (secondary, from search summary of llms.txt dated 2026-02-16)**: full-text ingestion and TDM of OA articles are permitted with attribution. A 2 s crawl delay is requested, with an OAI-PMH endpoint and a sitemap. Content is CC BY.
- **Risk**: the host blocks the fetcher outright. Robots could not be verified, so it must be treated as disallowed until it is.
- **Recommendation: Candidate with conditions.** Approve only if robots.txt fetches cleanly through the proxy. Prefer OAI-PMH. MDPI is valuable for engineering, agriculture (Agronomy, Agriculture) and chemistry (Molecules).
- Sources: https://www.mdpi.com/robots.txt (403) ; https://www.mdpi.com/llms.txt (403; content known only via web search)

## 7. www.frontiersin.org (Frontiers)
- **robots.txt**: `*` group has `Allow: /` and disallows `/images/`, `/production/`, `/review/`, `/mail/` and `/admin/`. `/articles/` and `/pdf` are allowed. No Crawl-delay and no AI groups.
- **TDM/terms**: articles are CC BY. However, Conditions §16 ("Prohibited Activities") bans "Any automated or robotic data collection, scraping or crawling Frontiers websites". This conflicts with robots.txt.
- **Emails**: the example article page shows a "Correspondence" line with a mailto link near the end of the article.
- **Recommendation: Not recommended** unless Frontiers gives written permission. The contractual ban overrides the permissive robots.txt.
- Sources: https://www.frontiersin.org/robots.txt ; https://www.frontiersin.org/RegisteredUserConditions.aspx

## 8. peerj.com (PeerJ)
- **robots.txt**: `*` group disallows `/ops/`, `/reviewer-match/*/` and `/errors/`, with `Crawl-delay: 2`. `/articles/` and `.pdf` paths are allowed. No AI groups.
- **TDM/terms**: the policies page returned **403**. Articles are CC BY. No TDM policy or API was found.
- **Emails**: the example article returned **403**.
- **Risk**: the 403s suggest bot protection.
- **Recommendation: Candidate with conditions.** Robots is permissive, but run one test fetch through the proxy before approval, and stop if it returns 403.
- Sources: https://peerj.com/robots.txt ; https://peerj.com/about/policies-and-procedures/ (403)

## 9. ieeexplore.ieee.org (IEEE)
- **robots.txt**: **fetch failed, HTTP 418** (a bot rejection).
- **TDM/terms**: library guides quote the licence terms as forbidding systematic downloading and robotic crawling. TDM requires prior notice to IEEE, and AI use is prohibited. The IEEE Xplore API (developer.ieee.org) needs a key and enforces call limits.
- **Risk**: the host is mostly paywalled; IEEE Access is the main OA title.
- **Recommendation: Not recommended.** Use the official API only, if ever.
- Sources: https://ieeexplore.ieee.org/robots.txt (418) ; https://developer.ieee.org/API_Terms_of_Use2

## 10. bg.copernicus.org (Copernicus Publications)
- **robots.txt**: a bare `User-agent: *` with no rules, so everything is allowed. No Crawl-delay. Other journal subdomains (e.g. soil.copernicus.org) should be checked one at a time.
- **TDM/terms**: CC BY 4.0 since 2017 (CC BY 3.0 before). No TDM restriction found.
- **API**: OAI-PMH at oai-pmh.copernicus.org, with full-text NLM XML from 2014.
- **Emails**: the example article marks a "CORRESPONDING AUTHOR" in the author block with a mailto link. PDFs follow the pattern `/articles/{vol}/{page}/{year}/bg-{vol}-{page}-{year}.pdf`. No challenge was seen.
- **Recommendation: Candidate.** Robots, licence and OAI-PMH are all clean.
- Sources: https://bg.copernicus.org/robots.txt ; https://www.biogeosciences.net/about/xml_harvesting_and_oai-pmh.html ; https://publications.copernicus.org/for_authors/licence_and_copyright.html

## 11. www.scielo.br (SciELO Brazil)
- **robots.txt**: two `*` groups, `Disallow: /admin` and `Allow: /`. Article (`/j/...`) and PDF paths are allowed. No Crawl-delay.
- **TDM/terms**: the site shows a CC BY 4.0 badge. Journal licences vary, and some are CC BY-NC. An OAI/RSS access page exists.
- **Emails**: not checked; my example URL was invalid (404).
- **Recommendation: Candidate.** Set a conservative throttle because the host publishes no Crawl-delay. Strong for Brazilian agriculture journals.
- Sources: https://www.scielo.br/robots.txt ; https://www.scielo.br/about/

## 12. pubs.rsc.org (Royal Society of Chemistry)
- **robots.txt**: **fetch failed, HTTP 403**.
- **TDM/terms**: RSC asks to be contacted before any TDM project. Its TDM page reserves TDM rights under DSM Directive Art. 4. It sells TDM licences.
- **Recommendation: Not recommended.** Robots could not be verified and rights are reserved. Gold OA titles (e.g. RSC Advances, Chemical Science) would need RSC's agreement.
- Sources: https://pubs.rsc.org/robots.txt (403) ; https://www.rsc.org/journals-books-databases/research-tools/text-and-data-mining/

## 13. www.beilstein-journals.org (Beilstein-Institut)
- **robots.txt**: `*` group has only `Disallow: /bps/`, `Disallow: /bjoc/keywordsearch` and `Disallow: /bjnano/keywordsearch`. Articles and PDFs are allowed. No Crawl-delay and no AI groups.
- **TDM/terms**: Beilstein-Institut OA Licence 1.2 (equivalent to CC BY 4.0) since August 2016. The terms say nothing on crawling.
- **Emails**: the example BJOC article has a "Corresponding author email" footnote and mailto icons in the author block. PDFs follow `/bjoc/content/pdf/1860-5397-<vol>-<no>.pdf`. No challenge was seen.
- **Recommendation: Candidate.** Fully OA and clean. Set a conservative throttle.
- Sources: https://www.beilstein-journals.org/robots.txt ; https://www.beilstein-journals.org/bjoc/terms

## 14. pubs.acs.org (ACS)
- **robots.txt**: the `*` group disallows `/action/`-style internals, `/Citation/`, `/DownloadFile/`, `/api/`, search and sign-in. `/doi/` and `/doi/pdf/` are not listed, so they are allowed. GPTBot, meta-externalagent and meta-externalfetcher get `Disallow: /`. No Crawl-delay.
- **TDM/terms**: ACS presents TDM as a paid service and does not allow warehousing of non-OA content. ACS Omega and ACS Au are CC BY or CC BY-NC-ND.
- **Risk**: the host is mostly subscription content. I did not fetch an article page, so challenge behaviour is untested.
- **Recommendation: Not recommended for the first wave.** If needed later, approve only 10.1021/acsomega DOIs, and only after ACS confirms.
- Sources: https://pubs.acs.org/robots.txt ; https://solutions.acs.org/?p=575

## 15. www.nature.com (Springer Nature: Scientific Reports, Nature Communications)
- **robots.txt**: `*` group has about 50 Disallows (`/search`, `/my-account`, and others). `Disallow: /articles/*.ris` is the only `/articles/` rule, and PDFs are not blocked. AI agents (ClaudeBot, GPTBot, CCBot and others) get `Disallow: /`. No Crawl-delay.
- **TDM/terms**: the Springer Nature TDM policy applies (about 1 request/s for direct downloads; the OA API for non-subscribers). Sci Rep and Nat Commun are CC BY.
- **Emails**: the example Sci Rep article returned a **303 redirect to idp.nature.com** (a cookie handshake). It was not followed.
- **Risk**: the host is mixed OA/paywalled, and the cookie redirect complicates fetching.
- **Recommendation: Candidate with conditions.** Restrict to s41598/s41467 DOIs, or use the OA API instead. Treat the idp redirect as a stop condition unless the owner rules otherwise.
- Sources: https://www.nature.com/robots.txt ; https://www.springernature.com/gp/researchers/text-and-data-mining

---

## Fetch failures (recorded, not bypassed)
- www.mdpi.com/robots.txt: 403; www.mdpi.com/llms.txt: 403
- ieeexplore.ieee.org/robots.txt: 418
- pubs.rsc.org/robots.txt: 403
- plos.org/text-and-data-mining/: 403
- www.cureus.com/terms_of_use: 403
- peerj.com/articles/4375/ and peerj.com/about/policies-and-procedures/: 403
- bmjopen.bmj.com example article: 403
- elifesciences.org example article: "Client Challenge" page
- www.nature.com example article: 303 to idp.nature.com (not followed)
- bmcmedicine.biomedcentral.com: 301 to link.springer.com (followed for robots.txt only)
- Not found (404, my URL guesses): Beilstein openAccess page, Copernicus data_mining page, SciELO example path
