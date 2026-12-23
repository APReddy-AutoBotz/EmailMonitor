# 122 — Contacts nobody has emailed yet

**Status:** built 2026-12-23 on the server. The switch "Leave out everyone your company has already emailed" was added the same day to All contacts, To check and Downloads. "Download these contacts" takes it along.

With 50 journals collecting authors, staff need to see who is still free to write to. The contacts list already carries who emailed an author last ([document 117](117-staff-names.md)), but it could not leave those authors out.

## What it does

* `GET /organizations/{id}/contacts?not_emailed=true` leaves out every address that anyone in the company has emailed, on any date and for any journal.
* A download takes the same choice: `"not_emailed": true` in the export request.
* Only an email that was really sent counts. A planned, skipped or failed one does not.
* It is off unless asked for, and then older links and requests stay the same.

It differs from rules that already exist:

| Rule | Leaves out |
|---|---|
| "New contacts only" in downloads | Addresses that are already in an earlier file |
| The 30-day rule ([document 116](116-recent-contact-rule.md)) | Nothing from the list; it stops a campaign from emailing the same author again too soon |
| This filter | Addresses anyone in the company has ever emailed |

Another company's emails never count, because they would reveal what that company does.

## Migration

`0070_not_emailed_filter` changes four functions and no data.

## Checks

`selectionHandoff.test.tsx` and `sourceWorkflow.test.tsx` cover the switch on the pages.

`test_not_emailed_tenant.py`: two authors and two companies, a planned and a sent email, pages of the list, the download count, and unchanged older requests.
