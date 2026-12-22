# 112 — Searches, contacts and files per journal

**Status:** Merged in #187, 2026-12-22. Work package WP-3.2, part 6.

A publisher runs many journals of its own (50 or more) and collects authors for each of them. The owner confirmed on 2026-12-22 that "journal" means the company's own journal. This is not the journal that published an article, which stays the separate `filters.journal` field.

## How it works (migration `0065_journal_searches`)

- **The search names the journal.** `journal_id` is an optional field of the job request. The request is stored once, cannot change, and is copied by retries, saved searches and scheduled runs, so all of them keep the journal. There is no second table to keep in step.
- **Only the tenant's own journals.** The application answers 409 for any other id. A trigger on `jobs` and `saved_searches` repeats the check. An archived journal is accepted, so its saved searches and retries keep working.
- **Filter.** `journal_id` limits contacts, article outcomes and exports. A contact belongs to a journal when one of the journal's searches found it, or reused it from an earlier search, the same rule as the job filter. The filter only narrows what the caller may already see.
- **File.** An export can be limited to one journal. The list of files and the downloaded file's name show it.
- **Screen.** New extraction, Contacts and Exports have a journal choice. It appears once the organization has added a journal.

## Measured

1,998 synthetic contacts, each from its own search for the same journal, research layout, CSV, disposable PostgreSQL 16 on a 4-core cloud machine, one run. With the journal filter: preview 3.8 s, create 6.4 s, claim 4.5 s, finish 4.4 s, download 4.6 s. Without it: 4.4, 7.4, 4.9, 4.6 and 4.6 s. Export statements may take 30 seconds.

## What stays company-wide

- **"Only new contacts".** A contact in Journal A's file is not new for Journal B.
- **Suppression and "already contacted".**

Open question for the owner: may Journal B email an author whom Journal A already collected, and after how long? Until that is decided, the company-wide rule above stays.

## Limits

- Searches made before this change have no journal and one cannot be added later. Their contacts appear under "All journals".
- The journal cannot be changed after a search is created. Start a new search for the right journal.
- The choice lists active journals only. Contacts of an archived journal appear under "All journals".
- Two journals that search the same article each get its contacts.
