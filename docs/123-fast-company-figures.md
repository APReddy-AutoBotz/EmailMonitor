# 123 — Fast figures for a large company

**Status:** built 2026-12-23 (migration `0071_fast_company_figures`).

[Document 121](121-figures-per-person.md) gave managers figures per person. Measured with the volume of a large publisher, they were far too slow. The cause was not the figures but the rule that keeps companies apart: it ran a full check for every row that a query touched.

## Measurements

Synthetic database: 50 people and mailboxes, 3,000,000 sent emails over a year, about 150,000 replies. Signed in as an owner, with the company rule active, on the build machine. The time is the whole dashboard: the existing figures plus the figures per person.

| Period | Emails | Before | After |
|---|---|---|---|
| 7 days | 60,000 | 6.5 s | 0.3 s |
| 30 days | 259,000 | 36.2 s | 1.0 s |
| 366 days | 3,000,000 | not finished after 100 s | 11.0 s |

A customer's server will give other times. A full year is still slow enough to notice; daily totals kept in a table of their own would fix that, and are not built. Each period was timed once per run, not under load from many people at the same time.

## What changed

* For `campaign_recipients`, `inbound_messages`, `reply_decisions` and `attention_items`, reading now compares each row with `allowed_tenant()`, which PostgreSQL works out once per query. It gives the session's company only if `tenant_allowed` accepts it, otherwise nothing, and then no row is visible.
* The check itself is the same function as before: valid session, active membership, active company.
* Adding or changing a row is still checked row by row.
* All other tables keep the old rule. They can move in the same way if a measurement shows the need.
* The index on sent emails now holds the campaign and the sender. Building it took about 2 seconds with 3 million emails; sending waits during that time.

The migration stops if one of the four rules isn't exactly the expected one.

## Checks

`test_company_once_tenant.py`: two companies see only their own rows; naming the other company, no company or nonsense shows nothing; an invalid session or a suspended company shows nothing; writing a row for another company is refused. With the check removed from `allowed_tenant()` on purpose, the test failed, as it should.
