# 121 — Figures per person

**Status:** built 2026-12-23 on the server and in the Excel file. The screen was added the same day: Replies, "Show the numbers", below the table by mailbox.

A manager of 50 people wants to see who sent how many emails and what came back. The reply dashboard counted per journal and mailbox only. It now also counts per person. No migration.

## What is counted

`GET /organizations/{id}/reply-dashboard` and its Excel file take the same period, journal and mailbox filters as before. `people` has one row for each person with activity in the period, the most emails first:

| Field | Meaning |
|---|---|
| `sent` | Emails this person sent in the period |
| `bounced` | Failed deliveries received in the period for emails this person sent |
| `replies` | Replies received in the period to emails this person sent, whenever they were sent |
| `reply_rate` | `replies` divided by `sent`; none if nothing was sent |
| `buckets` | Those replies by kind: `submission` is a manuscript, `question` an enquiry, `interested` an interested author; `undecided` has no decision yet |

`name` comes from [document 117](117-staff-names.md) and is empty until someone enters it. A row with `identity_id` null holds emails sent before the app recorded who sent them.

The sums agree with the totals: `sent` and `bounced` with the same totals, `replies` with `matched_replies`. A bounce or reply that belongs to no known email is in the totals only.

## Who sees it

Owners, admins and managers see everyone (`people_shown` is `everyone`). Everyone else sees only their own row (`own`), also in the Excel file. Company totals stay visible to every member, as before. This was my choice, because comparing colleagues is a manager's task; it is one line to change.

## Read the numbers with care

* The reply rate of a short period can mislead: replies to last week's emails count this week. It can be above 100%.
* A reply counts for the person who sent the email, not for the person who answered it.
* Journals and author lists differ, so a lower rate doesn't by itself mean poorer work.

## The screen

The table has a column each for manuscripts, questions and interested authors; every other kind, also "not sorted yet", is in "Other replies". A person without a name is shown as "Someone without a name" with the account ID, so two of them can be told apart. People who see only themselves are told so. The cautions above are on the screen in short form.

## Checks

`replies.test.tsx` covers the table on the screen.

`test_reply_dashboard_tenant.py`: two people, one reply, one bounce, sums against the totals, a role without the overview, the Excel sheet, emails without a sender, and a second company.
