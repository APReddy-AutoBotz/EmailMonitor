# 117 — Staff names, and who emailed an author

**Status:** built 2026-12-23, tested with synthetic data and two tenants. Second part of step 1 of the plan for companies with 50 or more journals, and the base for figures per person. The screens were added on 2026-12-23.

## Why

An account holds only an id from the sign-in service. With 50 or more employees, a manager could not tell who did what. The app also recorded who made and who approved a campaign, but not who sent each email.

## Names

* Each company gives its own people a name of 1 to 80 characters. Owners and admins can name anyone in the company; everyone else can name only themselves. Everyone in the company can read the names.
* A name is typed in by the company. It is not read from the sign-in service, and no email address is stored.
* A name can be changed or taken away. The activity log records that it changed and by whom, not the name itself.
* People who left keep their name in the list, so their earlier work can still be understood. Take the name away if it should not stay.
* Names are per company. Someone who works for two companies has a separate name in each, and neither sees the other's.
* Invisible and control characters are refused, because they could make one name look like another. The two joiners that Indian and Persian scripts need are allowed.

## Who sent each email

* The database writes the signed-in person on every email it records as sent. The application cannot write someone else.
* Emails sent before this change show no sender, because it was not recorded. Skipped and failed ones have none either.

## Who emailed an author

* The contacts list now says, for every listed contact the company has emailed: when, for which journal, in which campaign and by whom. Only the latest email is shown.
* It goes by address, so an email from any journal of the company counts, also when the address was found in another article.
* It covers all time, not only the waiting period of document 116. Another company's emails are never shown.
* It stands beside the contact, not in it, because a contact is fixed evidence that downloads copy.

## API

* `GET /organizations/{id}/people`: `identity_id`, `role`, `status`, `name` (or null), `name_revision` (0 when never named). Use it to show a name wherever another answer has a person's id (`created_by`, `approved_by`, `sent_by`, the assignee of a reply, the activity log).
* `POST /organizations/{id}/people/{identity_id}/name`: `name` (or null) and `expected_revision`.
* `GET /organizations/{id}/campaigns/{id}/recipients` now also has `sent_by`.

* `GET /organizations/{id}/contacts` now also has `last_emailed`: a list with `batch_id`, `association_id`, `sent_at`, `campaign`, `journal`, `sent_by` and `sent_by_name` (the last two can be null). Contacts that were never emailed are not in it. The contract `result-contacts.schema.json` has it too.

Migration `0069_staff_names` adds the table `member_names` and the column `campaign_recipients.sent_by`.

## Screens

* **Settings, "Names of your people":** owners and admins can name everyone, others only themselves. It loads only when opened.
* **Contacts:** under the address, the last email to it: when, for which journal, by whom and in which campaign.
* **Email, "See people":** who sent each email. **Replies:** who has a reply. **Activity log:** the name above the account ID.
* A person without a name is shown as "Someone without a name", never with a guess. If the names cannot be loaded, it says "Name not loaded".

## Not built yet

* Names in the decisions of the proof window, which still shows the account ID.
* A filter for contacts nobody has emailed yet.
* Figures per person for managers.
