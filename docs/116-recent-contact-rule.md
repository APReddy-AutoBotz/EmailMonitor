# 116 — One author, many journals: skip people we emailed recently

**Status:** built 2026-12-23, tested with synthetic data and two tenants. First part of step 1 ("ownership and a company-wide duplicate check") of the plan for companies with 50 or more journals. The number of days is waiting for the owner's confirmation; 30 is used until then.

## Why

Before this, two journals of the same company could email the same author on the same day. The send path checked the do-not-contact list, but not whether a colleague had just written. With 50 journals and 200 emails a day each, one author could get many messages in a week, which leads to spam complaints.

## The rule

* After any campaign of the company has emailed an address, every campaign of that company skips it for **30 days**. The skipped recipient gets the state `skipped_recent`, and the campaign moves on.
* The owner or an admin can set another number, from 0 to 365. 0 switches the rule off. Every change is in the activity log.
* The company's own test addresses are exempt, so a test campaign can be repeated.
* It works per company. Another company's emails are neither seen nor counted.
* It looks only at messages that were really sent. Skipped and refused ones do not count.
* Do-not-contact always comes first and never expires.

## How it is enforced

* Migration `0068_recent_contact_rule` adds the table `recontact_rules`, the function `recent_contact(organization, address, time)` and an index on sent messages by address.
* `send-next` asks the function just before a message is handed over. It locks the address until the send is recorded, so two mailboxes sending at the same moment send one message.
* The guard on the send log asks again and refuses the record with `RECENTLY_CONTACTED`.

## API

* `GET` and `POST /organizations/{id}/recontact-rule`: `days` and `revision`. Everyone in the organization can read it; changing it needs the owner or an admin.
* `GET /organizations/{id}/campaigns/{id}/recipients`: a waiting recipient who would be skipped now has `recent_contact` with `sent_at`, `campaign` and `journal` of the latest email.

## Not built yet

* The screens: the setting, and the note beside a waiting recipient. They come with the new Email and Settings pages (document 114).
* A mark in the Contacts list for people who were already emailed (NR-F10). Research downloads already show "Already contacted".
* Who a contact belongs to, and figures per person.
* Emails that staff send outside EmailMonitor are not known to it.
