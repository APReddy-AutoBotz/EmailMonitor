# 111 — Large contact downloads

**Status:** Merged in #185, 2026-12-22. Work package WP-3.2, part 5 (NR-F10, NR-F12).

Publishers collect hundreds of contacts per journal per day and work from an Excel or CSV file. This document records what stopped large files, what changed, and what is still limited.

## What was wrong

| Problem | Evidence |
|---|---|
| Large files did not finish. Every contact is checked against the caller's session, the source policy and the retention rules several times, and PostgreSQL planned the small SQL functions behind those checks again on every call. | On a disposable PostgreSQL 16, creating an export of 500 contacts hit the 5-second statement limit. |
| "New contacts only" missed contacts. It was applied to the first 2,001 contacts in storage order, not to all of them. | Migration 0063, statement limit lifted for the test: 1,001 contacts exported, 1,400 new ones added, and the next "new only" file held 1,001 with no message about the other 399. |
| A file of about 2,000 contacts did not fit the 2 MiB snapshot and 8 MiB unpacked-spreadsheet limits. | Synthetic contacts of realistic length: the research layout failed between 1,000 and 1,200 contacts, the standard one between 1,600 and 1,800. |

## What changed (migration `0064_large_downloads`)

- **Speed.** The helpers keep their plan (PL/pgSQL, as migration 0015 did). Their expressions are unchanged and still read current data on every call. Checks that depend only on the caller or the job are made once per statement; `association_batch_current` holds the part that depends on the batch. Export statements may take 30 seconds; all other reads keep 5.
- **Nothing missed.** `result_contacts` applies "new only" and the dates while it selects. A "new only" file takes up to 2,000 contacts (or 4 MB of contact data) and sets `more_contacts` when others remain. They stay new for the next file. Without "new only", more than 2,000 matches are refused with HTTP 413 and a message, never cut short.
- **Dates.** `found_from` (inclusive) and `found_to` (exclusive) compare with the time the article was read, the "Found at" column. A reused article keeps its original time.
- **Size.** The snapshot limit is 12 MiB. The finished file and the tenant's export allowance stay at 8 MiB; the XML inside an XLSX may be 32 MiB before it is packed.
- **Screen.** One "Which contacts" choice: everything, only new, found today, choose dates. Days start in the organization's time zone.

## Measured

1,999 synthetic contacts, each from its own job, research layout, CSV, disposable PostgreSQL 16 on a 4-core cloud machine, one run: preview 4.6 s, create 6.8 s, claim 4.7 s, render 0.2 s, finish 5.3 s, download 4.4 s. Other hardware will differ.

## Limits that remain

- **"New" means "not in an earlier file", downloaded or not.** Files are kept for up to 24 hours. If nobody saved one, its contacts no longer count as new; choose dates to get them again. Revoking a file before it expires makes its contacts new again.
- **Two people creating a "new only" file at the same moment can get the same contacts.**
- **The export worker holds the shared admission lock while it checks a file**, about 5 seconds each for claim and finish at 2,000 contacts. Other background work may wait or retry in that time.
- **The article list has its own limit of 2,000 articles** and ignores the contact choice. The screen leaves it out unless "Everything" is chosen or it is switched on.
- Reading speed and the monthly article limit are separate work. A file per journal: [document 112](112-searches-per-journal.md).
