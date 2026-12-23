## Browser check no longer loses its replies

- An automatic check of sign-in sometimes timed out. A likely cause is fixed: the check could stop reading replies when its container was full. Nothing in the app changes.

## Live article reading can be allowed on an installation

- `setup.py live-source` records the owner's approval and prepares the services. It reads nothing by itself: a source policy approved in the app is still needed.

## Google sign-in can reach Google

- The two addresses that Google sign-in still needed are on the approved list, after the owner's approval. They are used only for signing in.

## Approve Europe PMC for regular use on a page

- Settings, "Where we can search", now has a page part to approve reading real articles from Europe PMC for 30, 90 or 180 days. Before, this needed a technical request. It appears once the person who runs the server has turned the source on; nothing is switched on by this update.
- Find authors now checks the approval of the source you chose. Before, it always looked at the sample source.
- A paused sample source no longer offers "Turn on again", because that never worked. Ask for a new approval instead.

## The demo starts with one command, also on Windows

- `scripts/demo.py` starts the demo with sample data. An automatic check now tries it on Windows for every change.
- Git no longer changes line endings when the project is downloaded on Windows.

## Manager figures are fast for a large company

- With 3 million emails, the figures for a month now take about a second instead of 36. Each company still sees only its own data.

## Contacts nobody has emailed yet

- The contacts list and downloads can leave out every author that anyone in your company has already emailed. The switch is on All contacts, To check and Downloads.

## Managers see figures per person

- The reply figures now also count per person: emails sent, failed deliveries, replies, and what kind of replies they were. Owners, admins and managers see everyone; everyone else sees only their own figures. They are on Replies, under "Show the numbers", and in the Excel file.

## Restoring a backup brings the app back

- After a restore on a new computer or an empty database, the app now starts. Before, the data came back but the app did not.
- A restore pauses approved campaigns, because the backup doesn't know about emails sent after it. Check, then resume them (document 120).
- Updating also works on Windows, and the computer stays on the new version afterwards.

## One command installs the whole app

- A new setup command installs EmailMonitor on a Windows or Linux computer with Docker: passwords, certificate, database, first owner, company and services. It replaces about ten manual steps and can be repeated safely (document 119).
- Signing in with Google on a new installation still needs two Google addresses to be approved.

## A new installation can be set up from the start

- On a new installation the first person now sees a setup page after signing in. It shows their account ID, which the setup command needs to make them the owner. Nobody gets access before that.

## People have names

- Your company can give each of its people a name, so managers can see who did what. Owners and admins can name anyone; everyone else can name themselves. The names are in Settings under "Names of your people", and they show in Email, Replies and the activity log.
- Each email now records who sent it. Emails sent before this update show no sender.
- Contacts shows who in your company last emailed an author, when and for which journal.

## Two journals no longer email the same author within 30 days

- When anyone in your company has emailed an author, all your journals now skip that author for 30 days. An owner or admin can choose another number of days or switch it off. The number is in Settings under "Writing to the same person again", and in Email "See people" shows who would be skipped and why.
- Your own test addresses can still be emailed as often as you like.

## A page about running it on your own computer

- A new page (document 115) explains how to try the demo on any computer without Docker, how the full app is installed, and what is still missing for that. The start command in the README named the wrong server, so sign-in could not work; it is corrected.

## The last pages in plain words (WP-3.2)

- Open access articles, the lower part of "Check the proof", status words and the activity log use plain words.
- Results on Open access articles fit on the page.
- What is saved, who may decide and what a file holds did not change.

## Searches save articles faster

- Saving the matches of an article with many authors takes less than half the time in our test. The checks on who may save and from which source stay; they now run once before and once after each article instead of for every row.
- Articles waiting in a search are no longer put in the queue again every five seconds. A lost one is still picked up again.

## The article reader starts again after an update

- Since images carry a release version, the isolated part that reads live articles refused to start, so live searches could not work on an updated installation. It now accepts the version and still refuses every other application setting.

## Plain words in Settings (WP-3.2)

- Organization and mailboxes, Where we can search, Usage and Activity log use plain words, and so do deleting a search and "Do not contact".
- What each button does, who may use it and what cannot be undone did not change.

## Clearer Email and Replies pages (WP-3.2)

- Email has two steps: write a message, then send it to contacts. Choose a search by its topic and tick the people; no more typing IDs.
- See a message as a chosen contact would get it before you use it.
- Replies opens with the ones that need an answer, and you can read each one there.
- Who approves, who can get email and when it is sent did not change.

## Plain words in Find authors and Contacts (WP-3.2)

- Searches are listed by their topic or link instead of a long ID.
- New search, Searches, All contacts, To check, the proof of a contact and Downloads use plain words. A few panels, and the Email, Replies and Settings pages, still have the old wording.

## App searches can read articles from the PubMed Central download service

- Searches started in the app can now read articles from PubMed Central's free download service, which was much faster in our trial. It stays off for a company until the operator sets it up and an owner or admin approves a source policy that names it. Speed in the app has not been measured yet.
- The monthly limit is now 50,000 articles per company instead of 5,000. Companies at 5,000 move to 50,000 with this update; lower limits you chose stay. One search still reads at most 500 articles.
- Contacts found this way still wait for a person to accept them.

## A shorter menu and a new Home page (WP-3.2)

- The menu has six entries instead of thirteen: Home, Find authors, Contacts, Email, Replies and Settings. Related pages are tabs at the top of the page.
- Home shows what is waiting for you, the four steps of the work and your latest searches.
- Navy stays the main colour. Deep orange marks the main button and the open tab.
- The menu, page titles and safety notices use plain words. The pages themselves are changed in later parts.

## Trial: articles from the PubMed Central download service

- The command-line search run can now read articles from PubMed Central's free download service instead of Europe PMC (`--full-text pmc-cloud`). This is a trial to measure how many contacts a day it gives. Searches started in the app are covered above.
- The run report now shows where articles were read from and how many contacts came from each licence.

## Contacts and files per journal (WP-3.2)

- When you start a search you can choose which of your own journals it is for. Retries, saved searches and scheduled runs keep the journal.
- Contacts can be limited to one journal, and a download can hold one journal's contacts only. The file name and the list of files show the journal.
- "Only new contacts" and the do-not-email list still look at the whole company, not at one journal.
- The choice appears once your organization has added a journal in Settings.

## Large contact downloads work, and new contacts are no longer missed (WP-3.2)

- A download of several hundred contacts used to stop at the database's 5-second limit. One Excel or CSV file now holds up to 2,000 contacts.
- "Only new contacts" now finds every new contact. Before, it looked at the first 2,001 contacts only and left out later ones without saying so. If more than 2,000 are new, the screen says so and the next file holds the rest.
- The download screen has one choice for which contacts to include: everything, only new contacts, found today, or dates you choose. Days follow the organisation's time zone.
- If too many contacts match without one of these choices, the screen says so and suggests what to change.

## Microsoft 365 inboxes can be read

- With mail reading and Microsoft 365 both switched on, "Check now" and the 10-minute schedule now read the Inbox of each connected Microsoft 365 mailbox. Only messages from the last 7 days are read the first time, and nothing in the mailbox is marked as read, moved or deleted.
- Gmail mailboxes are still never read; EmailMonitor only asks Google for permission to send.

## Mailboxes stay signed in when Microsoft renews their sign-in

- When Microsoft (or Google) hands back a new sign-in token while sending or checking a mailbox, EmailMonitor now keeps it, sealed like the original, and uses it next time. Mailboxes no longer need signing in again every 90 days.
- Signing a mailbox in again still replaces everything kept before.

## Gmail mailboxes can be connected for sending (decision D5)

- Owners and admins can now enter their organisation's own Google app on the Settings screen and sign each Gmail mailbox in with Google. Campaigns, digests and acknowledgements can then be sent from it.
- EmailMonitor only asks Google for permission to send. It never reads Gmail.
- The deployment operator turns this on with `provision api --google-mail`.

## Campaigns can be sent from Microsoft 365 mailboxes

- Approved campaigns, manager digests and acknowledgements can now be sent from a connected Microsoft 365 mailbox, once the deployment operator turns sending on with `provision api --microsoft-mail --sending`. Sending stays off until then.
- Only the mailbox's own address can appear as the sender, and only that organisation's mailboxes can be used. Secrets are opened only for the moment of sending and never appear in replies or logs.
- Microsoft can renew a mailbox's sign-in during sending; that renewal isn't kept yet, so sign each mailbox in again within about 90 days.

## One-click unsubscribe and "where we found your address" (decision D6)

- Every campaign message now says where the address was found: the article's title and the web page it came from.
- Campaign messages can now carry a one-click unsubscribe link, which Gmail and Yahoo expect from bulk senders. Opening the link only asks the reader to confirm. Confirming it, or the mail provider's own unsubscribe button, stops all further messages from that customer to that address.
- The link needs a public web address that forwards to EmailMonitor. A PC install doesn't have one, so the link stays off until the owner sets one with `provision api --unsubscribe-origin`. Until then, messages keep the reply-to-unsubscribe line.

## Sender details and go-live per customer (decision D6)

- Owners and admins now enter their organisation's legal name and postal address on the Settings screen. Every campaign message ends with them, above the opt-out line. A campaign can't be approved until they're entered.
- A customer can now be switched live, so its campaign mail, digests and acknowledgements may go beyond its seed addresses. Only the deployment operator can do this, with `provision go-live` and a reference to the owner's go-ahead. It can't be changed or undone from the app. Suppression, pacing and every other check still apply.
- No customer is live yet. Until one is switched live, sending stays limited to seed addresses, as before.

## Microsoft 365 mailboxes can be connected (document 106)

- Owners and admins can now enter their organisation's Microsoft 365 app on the Settings screen, and sign each Microsoft 365 mailbox in with Microsoft. After signing in, the browser shows whether the mailbox was connected, and why not if it wasn't.
- The server reaches only Microsoft's sign-in and mail hosts, through the outbound proxy. The owner approved both hosts on 2026-12-12. The operator switches this on with `provision api --microsoft-mail`.
- Nothing is sent from these mailboxes yet. Sending comes with the sending dispatcher.

## Jev can be switched on for reply decisions (WP-5.2b, document 103)

- The owner approved sending minimised reply text to Jev on 2026-12-12. The egress proxy now allows `openrouter.ai`, and the API can offer Jev once the operator adds the OpenRouter key and runs `provision api --decision-provider`.
- Each organisation still decides for itself. An owner or admin turns Jev on in the decision settings and acknowledges the notice. Each organisation has a daily spending cap (1.00 by default). Past it, replies go to a person.
- Nothing calls Jev until the key is in place. Adding the key is the owner's step.

## Licence decided: proprietary, with third-party notices in every image (decision D7)

- The owner chose option A on 2026-12-12. `LICENSE` now says that the software is proprietary: customers get rights only under a separate written agreement, for their own journals, with no redistribution.
- Each application image now includes the licence and a generated list of third-party components and their licences (`THIRD-PARTY-NOTICES.md`).
- Still for the owner: the legal entity named as copyright holder and the customer agreement text, with counsel.

## A warning before the monthly allowance runs out (WP-7.2)

- The Dashboard and Usage screens now show a warning once 80% of the organisation's monthly article-resolution allowance is used, and an alert when it is used up. Both give the date it resets (the first day of the next month, UTC).
- Every member sees it. The app already refused new articles at the limit; now people can see the limit coming. No limit has changed.

## One API serves every active customer without hand edits (WP-7.2)

- A new `provision api` command writes the API configuration again for every active customer organisation, so adding or removing a customer no longer means editing the bindings by hand. It creates no logins, keeps the sign-in settings, and keeps the replaced file as `api.json.previous`.
- The same command switches the scheduler, mail reading and metrics on or off. A switch left out of a run is off.
- Fixed: `provision tenant --identity-file` refused every identity file, because the configuration check didn't accept the file's lists. It now checks the configuration the way the API reads it.

## Self-hosted installs can collect health metrics (WP-7.1)

- The API can now serve a small set of health numbers at `/metrics` for a monitoring tool such as Prometheus: the running version, whether the database is ready, uptime, and request counts by method and result class (for example "GET, 2xx").
- It records no addresses, organizations, people or message content.
- It is off by default. An operator turns it on by creating a token once (`provision metrics-token`), naming it in `api.json` and starting with `compose.metrics.yaml`. Only a request with that token gets an answer; anyone else gets "not found". The steps are in document 99.

## Reply decision settings on the Inbox screen (WP-5.2)

- The Inbox screen now shows how replies are sorted: rules only, or the external provider (Jev). It also shows the data notice exactly as the server holds it, when the notice was acknowledged, and this month's external decisions, tokens and cost.
- Owners and admins can change the settings there. The external provider can be chosen only when the deployment has one and the notice has been acknowledged. Each bucket can have its own confidence threshold from 0.5 to 1. A blank threshold means the default, 0.9.
- No deployment has an external provider yet, so every reply that isn't a bounce or an automatic reply still goes to a person.

## See the monthly usage statement on the Usage screen (WP-7.2)

- Owners, admins and managers can now open the monthly usage statement on the Usage screen. Choose one of the last 12 months (UTC) to see the counts of jobs, emails, digests, inbound messages and decision-provider use, and download it as CSV.
- It shows counts only, no message or contact content. Prices, invoices and payment are still not built.

## A Manager role for approving campaigns (document 109)

- Owners and admins can now give a member the Manager role. A manager approves campaigns, sets up and sends the manager digest, and reads the monthly usage statement. Like every member, a manager also reads results, the dashboard and the inbox.
- A manager can't prepare, send or pause campaigns, manage members, mailboxes or their passwords, switch the decision provider on, work the reply queue or export contacts. The database enforces this as well as the screens: a manager's approval can change nothing in the campaign except its approval.
- The owner approved this on 2026-12-11 (decision R1, option A). A campaign doesn't need a second approver (R2), and managers don't export (R3).

## The sign-in check now reports the browser container's task count when it fails (CI)

- The installed sign-in check sometimes stalls after the callback page has arrived, even when CPU and memory are idle. Giving the browser 2 CPUs did not help, so that change was closed. The browser container is limited to 128 tasks (processes and threads together), and a full Chromium with one page already uses about 100. When the limit is reached, a new renderer can't start and the navigation never finishes.
- When the sign-in fails, its timing report now includes the container's task count, the highest count where the kernel records it, and how many times a new task was refused at the limit. This shows whether the limit is the cause before any limit is changed. The check itself and its limits are unchanged.

## The scheduled digest test no longer depends on today's date (WP-6.2)

- The test set its clock to a fixed day, 2026-12-11, and expected the next digest to be not yet due. The database compares the schedule with its own clock, so from 13:00 UTC that day the digest was already due and the test failed on every branch. The test clock is now a day ahead of the real time. The app itself is unchanged.

## Mail reading can now be switched on for an approved mailbox (WP-5.1)

- The owner approved the setup in document 108. The proxy now opens port 993 (IMAP over TLS), but only to mail servers on a separate list. That list is empty until a mailbox is approved, and web hosts can still only use port 443.
- The mailbox setup check now logs in to IMAP only, so nothing connects to an outgoing mail server before sending goes live.
- Reading stays off by default. An operator turns it on by creating the mailbox key once, provisioning with `--mail-reading` and starting with `compose.mail-reading.yaml`. The steps are in document 108.

## Reading real mailboxes is built, and stays off until approved (WP-5.1)

- The app can now read new messages from an IMAP mailbox. It opens the inbox read-only, so nothing is marked as read, moved or deleted. Each check reads only messages it hasn't seen before, and the first check goes back 7 days. It reads at most 500 messages per check and skips any message over 10 MB.
- It is switched off in every installation. Document 108 lists what the owner needs to approve before it connects to any mail server: going through the egress proxy on port 993, the exact mailbox hosts, an IMAP-only setup check, and loading the key.

## An Inbox screen for the messages read from your mailboxes (WP-5.1)

- A new Inbox screen lists the stored messages. Choose a mailbox (or all), a kind (reply, bounce, automatic reply or new message, or all) and a period (the last day, 7, 30 or 90 days), then press "Show messages".
- Each message can be opened to read its text as received. Nothing in a message is followed or acted on, and the screen changes nothing.

## Open the messages behind the reply numbers, in your own time zone (WP-6.1)

- On the Dashboard, the reply and bounce numbers for each mailbox (and the totals) now open the matching messages: when each arrived, who sent it, the subject and its kind. "Show" displays the message text as received. Nothing in a message is followed or acted on.
- The daily and hourly trend now starts each day or hour in your time zone instead of UTC. The spreadsheet download names the time zone it used.

## New searches look for all authors with a published email by default (decision D3)

- The owner decided on 2026-12-11 that new keyword searches should collect every author who published an email address, not just first and corresponding authors. The New extraction and Open Access wizards now start with "All authors with a published email". You can still choose corresponding or first authors for a job. Every contact still needs its own evidence, and a first author never inherits a correspondent's address.

## Manager digest settings on the Dashboard (WP-6.2)

- Owners and admins now have a "Manager digest" section on the Dashboard. There they can switch the digest on or off, choose daily at an hour (UTC) or hourly, pick the sending mailbox and type up to 20 recipients. They can also preview the next digest and send it now, after confirming. Until go-live it still goes only to seed addresses, and a period is never sent twice. Other members don't see the section.

## Opt-outs by the unsubscribe address are applied when the inbox is read (WP-5.4)

- Every campaign message carries an unsubscribe address. When someone uses it, their mail program sends a message with the subject "unsubscribe". Reading the inbox now turns such a message into an opt-out at once, but only when it comes from an address this mailbox actually sent to. A stranger writing "unsubscribe" adds nothing. The message body is never read for this, and each opt-out is recorded in the audit log.

## Create campaigns on the screen, with an optional warm-up for new mailboxes (WP-4.3)

- The Campaigns section now has a "New campaign" form. You pick a name, a template, a checked mailbox and the pacing, then enter a job ID and tick its accepted contacts. Addresses come only from results and can't be typed. The campaign is saved as a draft, and an owner or admin still approves it before anything is sent. Sending stays limited to seed addresses until go-live.
- A campaign can warm up a new mailbox. On the mailbox's first sending day it may send 20 messages, then 40, then 80, doubling each day until it reaches the daily cap. The ramp is counted from the send log in the campaign's time zone, so it holds after restarts. Warm-up cannot be changed after approval. A send held back by it reports "warming up".

## Know which contacts were already emailed, and count only new ones towards a goal (WP-3.2)

- The research export's Status column now says "Already contacted" when a campaign of the same organization has sent to that address. This comes before "Already exported", which comes before "New".
- A job with a contact target can count only new contacts: addresses that were exported or emailed before the job started do not count. The wizard has a checkbox for it under the target, and the job page then says "New contacts found". A saved search keeps the choice for its repeats.

## Live Europe PMC searches return the newest articles first (WP-3.1)

- A live Europe PMC keyword search used to list articles by relevance, so a job with a contact target could stop on older articles. The search now asks Europe PMC to sort by date, newest first, for durable live jobs, the live run and the multi-source discovery path. Paging keeps the same order. Exact DOI lookups stay unchanged. Not yet confirmed against the live service; the next live run on the owner's PC will show it.

## Measure why the installed sign-in check sometimes times out (CI diagnostics)

- The automatic sign-in check in CI sometimes fails on a busy test machine, even for changes that don't touch sign-in. It now also measures how late the test program itself was during sign-in. The next failure will show whether the program was stuck or whether it was waiting on the app. Nothing in the app changes.
- The first failure after this change showed the test program stalled for about 10 seconds during sign-in. The check now also records whether the test browser's small container was short of memory or CPU at that moment, so the next failure points to the fix.

## Saved searches run on their schedule (document 107)

- A saved search set to daily or weekly now gets its new draft job automatically when it is due, just as if someone pressed "Run now".
- The job waits as a draft. A person still plans, approves and starts it, so no search runs against a source by itself.

## Manager digests can now go out on schedule (document 107)

- When an owner or admin switches the reply digest on, it is sent automatically each hour or each day at the chosen time, through the same steps as "send now".
- Each period goes once. Until go-live it reaches only seed addresses, and the scheduler can't change the digest settings or add recipients.
- Nothing is sent from any deployment until sending is switched on at go-live.

## Turn automatic inbox checks on or off from the mailboxes screen (document 107)

- Each mailbox now shows whether automatic checks are on, how often they run, when the last one ran and what happened, and when the next one is due.
- An owner or admin can turn them on (every 10 minutes or every hour) or off. Everyone else only sees the state.

## Automatic inbox checks can now run on their own, still off by default (document 107)

- Setting up an organization now also creates its scheduler identity.
- A new setup switch lets the app check due schedules once a minute. It is off unless the owner turns it on, and each mailbox's schedule is also off until an owner or admin enables it.
- Reading mail still waits for the owner's approval of the Microsoft 365 connection, so for now a scheduled check only records that reading is off. The screen for turning schedules on comes next.

## Automatic inbox checks: built, off until switched on (document 107)

- The owner approved the scheduler design. Each organization now has its own "scheduler" identity, so the audit log shows the system, not a person, did the automatic work. It can only do inbox work: read new mail, sort replies and send acknowledgements where those are switched on. It can never approve or send campaigns.
- An owner or admin can turn automatic inbox checks on for each mailbox, every 10 minutes (default) or hourly. They are off until someone turns them on.
- Nothing runs by itself yet: the timer that starts the checks, a provisioning step and the screen come next, and reading mail still needs the owner's approval.

## Backup, restore and upgrade rehearsed automatically (document 99)

- A new automatic check installs the previous release with sample data for two organizations, backs it up, restores it into a brand-new database, and upgrades it to the current release. It then confirms that nothing changed, that the organizations' data is still separated, and that a damaged or too-new backup is refused. It uses the real backup and restore commands from the install guide. Building and starting the full application is still the run on the owner's PC.

## Scheduler design for review, with its timing logic (document 107)

- Document 107 proposes how automatic inbox checks, digests and saved searches would run without a person. Each organization would get its own narrow "scheduler" identity, so the audit log never says a person did what the system did. Nothing runs on a schedule yet, because the owner needs to review this first.
- The timing logic is built and tested: daily and weekly times stay at local time across daylight-saving changes, missed runs are caught up once instead of all at once, and a busy organization cannot hold up the others.

## Microsoft 365 sign-in for mailboxes, ready but not connected (WP-4.1 part 2, document 106)

- Microsoft 365 (Outlook) mailboxes can be connected by signing in with Microsoft instead of storing a password. Each organization registers its own app with Microsoft. The sign-in only works for the person who started it, expires after 10 minutes, and must be done with the mailbox's own account. Tokens are stored encrypted and never shown.
- Sending through the Microsoft mail API is built and tested against a mock provider. Nothing can reach Microsoft until the owner approves its hosts and registers the app.
- Gmail sign-in is not built. It waits for the owner's decision on Gmail (D5).

## Automatic "we received your message" replies, off by default (WP-5.4b, document 105)

- A journal can send a short, fixed acknowledgement to replies the classifier is very sure about: submissions, interest, review accept or decline, and questions. Each category is enabled separately, and only after it has been measured at 97% precision or better. Unsubscribes, complaints, spam, bounces and automatic replies are never answered.
- Only one acknowledgement is sent per conversation, and at most one per person per day, threaded under their message. While sending is limited to seed addresses, acknowledgements reach only seed addresses too. Every attempt is recorded and cannot be changed afterwards.
- It is off for every deployment until the owner approves it.

## Accuracy check for reply decisions (WP-5.3, document 104)

- A set of 204 made-up replies in five languages, and a tool that scores how often reply decisions are right: per category, per language, and at each threshold. The tool can replay answers recorded from a real Jev run, so the paid run is made once.
- Measured today without Jev: bounces and automatic replies are all recognised. Every other reply goes to a person. Jev's own numbers wait for the owner's approval to call it. Until then the thresholds stay at 0.90, and no category may be acknowledged automatically.

## Jev connection ready but switched off (WP-5.2b, document 103)

- The reply-decision provider (Jev, through OpenRouter) now has a real connection through the egress proxy. Provider errors become short codes. A failed server call is retried once at most, and a "too many requests" answer is never retried. Each organization has a daily spend cap; once it is reached, replies go to a person without calling Jev.
- It stays off: nothing calls Jev until the owner approves sending reply text out and turns it on. Document 103 lists the steps.

## Security review of mailboxes, campaigns and the inbox (document 102)

- A mailbox's mail server can no longer be an IP address or a name that points inside the deployment, so the login check can't be used to reach internal services.
- A campaign takes only contacts whose address is exactly one valid address. Sending checks again that each message goes to exactly the one chosen person.
- Very large incoming messages (over 10 MiB) and messages that can't be read are counted and skipped without stopping the rest. A reply dated in the future is filed at the time it was read.
- Document 102 lists what was reviewed, what was fixed and five accepted risks for the owner.

## Service package file cap raised to 512 (accepted by the owner, 2026-12-10)

- The deployed service package holds 383 of its 384 allowed files, so the next modules (Outlook and Gmail sign-in, the scheduler) would be refused when packaged. The cap goes up to 512. The 16 MB size cap and the file-by-file checks are unchanged. The owner accepted it on 2026-12-10; document 19 records it.

## End-to-end flow test, and a privacy gap it found

- One test now runs the whole product in two tenants at once: search, contacts with evidence, export, a seed-only campaign, inbox ingestion, reply decisions, automatic suppression, the attention queue, a follow-up campaign, the reply dashboard and the usage statement. Both tenants find the same researchers. Each step checks that a reply, unsubscribe, bounce or privacy request in one tenant changes nothing in the other.
- Fixed: a privacy request (contact or domain) made after a campaign was approved left that campaign stuck. Every send attempt for that person failed with "Resource unavailable", and nothing else in the campaign went out. The send step now marks that recipient as skipped ("contact unavailable") and moves on. The database also refuses to record a send to any address covered by an active privacy request (migration 0048).

## Two flaky CI checks fixed at the cause

- The operator screen check sometimes failed with "request cap exceeded". The screen journey now makes 503 to 509 API calls, and the guard stopped at 512, so small timing differences tipped it over. The guard is now one shared budget of 1,024 used by the browser side, the relay and the receipt checks, with a test that keeps it at least twice the measured journey.
- The parser memory-limit check sometimes failed when Docker lost its own out-of-memory event and showed exit 137 without the out-of-memory flag. The probe now reports the memory limit it runs under and how much it holds. When Docker's flag is missing, the check passes only if the probe ran under exactly 128 MiB, held at least 64 MiB and was killed before it reached the limit. Anything else still fails.

## Owner decisions D5 to D7 laid out (WP-7.3)

- Document 101 sets out the three open owner decisions (Gmail for the hosted offer, legal review of outreach and the customer contract, and the software licence), the safe default the code keeps until each is decided, and what each answer would start. A new script lists third-party licences for the self-host package. Nothing was decided.

## Monthly usage statement for hosted customers (WP-7.2)

- Owners and admins can download a monthly usage statement (Find jobs and resolution units, emails and digests sent, inbound messages, external decisions with tokens and cost, mailboxes and members) as JSON or CSV, as the basis for monthly pricing. Document 100 describes onboarding, support access and offboarding for hosted customers.

## Self-host package (WP-7.1)

- Images now carry a release version (`EM_VERSION`), the API container has a health check, and `scripts/selfhost/ops.py` builds a release and takes, checks and restores backups and runs upgrades (backup first, then forward migrations, then a health check). Document 99 is the install guide for a publisher's own server. The commands have not yet run on an installed stack.

## Manager digest, off by default (WP-6.2)

- Owners and admins can set up a daily or hourly digest email with the dashboard's headline numbers and the oldest replies still waiting, preview it, and send it now. Until sending goes live it reaches only the owner's seed addresses, each period is sent at most once, and no deployment can send yet. The schedule and a settings screen come later.

## Reply dashboard (WP-6.1)

- The Dashboard screen has two new sections, each loaded only when opened. "Replies by journal and mailbox" shows, for the last day, 7, 30 or 90 days, what was sent, bounced and replied to, replies by bucket, what people answered and what is still waiting, with a trend and an Excel download. "Replies waiting for a person" lists the attention queue, where a person can assign an item to themselves and mark it replied or closed.

## Attention queue and automatic opt-out (WP-5.4)

- A reply asking to unsubscribe, or a complaint, now adds the sender to the suppression list automatically, and the action is logged. Every reply that needs a person goes into an attention queue, where it can be assigned and marked replied or closed; the time of the first human response is kept for the dashboard. Automatic acknowledgements are not built yet and stay off.

## Reply decisions, rules only for now (WP-5.2)

- Each stored reply can now be given a bucket. Bounces and automatic replies are settled by rules; everything else goes to "needs a person" unless an owner or admin switches on the external decision provider (Jev) after reading a notice that reply text leaves the deployment. A low-confidence or failed answer also goes to "needs a person". No deployment can call Jev yet.

## Inbox ingestion, test-only (WP-5.1)

- Each mailbox can now be checked for new mail with "check now". Every message is stored once by its Message-ID. Rules (no AI) mark bounces, auto-replies and real attachments, and link a reply to the campaign message it answers. A hard bounce of an address the organization sent to adds that address to the suppression list. No deployment reads a real mailbox yet; that needs the owner's sign-in and approval.

## Campaigns, test-only (WP-4.3)

- Campaigns join a template version, a checked mailbox and accepted contacts. They send nothing until an owner or admin approves them, and until go-live every message may go only to the owner's seed addresses. Each send respects the mailbox's daily cap, the minimum gap and the sending window, re-checks suppression just before it goes, and records the Message-ID. No deployment has a sender yet, so nothing can be sent outside tests.

## Journals and mailboxes (WP-4.1, part 1)

- Settings has a Journals and mailboxes section. Owners and admins add a journal, add its mailboxes (IMAP and SMTP now; Microsoft 365 and Google sign-in come later), store the password once (encrypted per organization, never shown again) and run a check that logs in without sending and looks up SPF, DKIM and DMARC. The real login test and DNS lookup are switched on in a deployment only after the owner approves those outbound connections.

## Live run names the landing-link host

- When a Crossref link points to a host that is not approved, the worker log now names that host (host name only), and the live acceptance summary adds `landing_pages_recorded`. The first live run showed no Copernicus links, and this makes the next run show where the articles are hosted.

## Message templates (WP-4.2)

- A new Templates screen keeps outreach subjects and bodies with numbered versions. Only the merge fields `{{name}}`, `{{first_name}}`, `{{last_name}}`, `{{article_title}}` and `{{affiliation}}` are allowed; anything else is refused when saving. Preview fills a template from one accepted contact of the organization and sends nothing. Owners, admins and operators write templates; every member reads them.

## Benchmark harness (WP-3.3)

- `python -m emailmonitor.discovery.benchmark` runs the eight fixed benchmark keywords of document 93 section 6 against live Europe PMC and writes the per-keyword workbooks, a counts-only `benchmark.json` (time to 100 contacts, yield, stop reason) and a 50-row-per-run audit sheet for the manual correctness check.

## Live Europe PMC searches take a publication date range (WP-3.2)

- A live Europe PMC keyword job can be limited to a publication date range (first publication, online or issue date). Saved searches now repeat on the live source, asking only for articles first published since the previous run. Journal and article-type filters are still refused, not ignored.

## Research export columns (WP-3.2, part 3)

- Exports can use the "Research contacts" columns of document 93 section 7: name, first and last name, email, role, affiliation, article title, journal, DOI, publication date and year, article URL, where the email was found, evidence excerpt, keyword or source link, licence, status ("New" or "Already exported") and when it was found. Migration `0039_research_export`. Standard exports are unchanged.

## Live acceptance can approve a publisher host (document 98)

- The owner-run live acceptance command takes `--publisher-host` and `--host-approval-reference`, so the first live landing-page run can approve the host without the web app. It uses the same request and approval calls as the Sources screen and reports landing-page outcome counts.

## Publisher hosts on the Sources screen (WP-2.4 follow-up)

- The Sources screen lists the organization's publisher hosts. A member who may acquire sources requests an exact host name; an owner or admin approves it with a reference or revokes it, each after a confirmation. The screen uses the existing routes and changes no server or SQL rule; approving a host never changes the egress proxy allow list.

## Saved searches (WP-3.2, part 2)

- A keyword search can be saved from the New extraction form with a name and an optional daily or weekly schedule. "Run now" creates a draft job limited to articles published since the last run, so repeats only look at new work. Migration `0038_saved_searches`. Schedules are recorded with their next run date; running them automatically is not built yet.

## Export new contacts only (WP-3.2, part 1)

- An export can leave out addresses that are already in an earlier export of the same organization ("Only contacts not in an earlier export" on the Exports screen). Revoked or failed exports do not count, and other organizations' exports never do.

## Goal progress on the job page (WP-3.1, part 2)

- The New extraction form has two optional fields: stop after a number of contacts, and a time budget in minutes. The job page shows the goal, contacts found, articles examined, yield, elapsed time and an estimate of the time left, and says why a goal job stopped.

## Jobs stop at a target number of contacts or a time budget (WP-3.1, part 1)

- A job can ask to stop once it has found a set number of contacts, or after a set number of minutes. The database checks this before each next article is started, skips the remaining articles with the reason "target reached" or "time budget reached", and finishes the job. Jobs without a goal behave as before.

## Landing-page contacts reach review and the export (WP-2.3, document 98 work package 4)

- Addresses found on an article's landing page join the article's contacts for review, with their page evidence. A page address is linked to an author only when the page names exactly one JATS author with the same name; nothing is accepted without a reviewer.
- Migration `0035_page_evidence_results`. An article whose page gave candidates goes to review instead of "no contact". Exports that contain a landing-page contact gain the columns "Evidence source" and "Evidence URL"; other exports keep their exact layout.

## Landing-page step in live jobs (WP-2.3, document 98 work package 3)

- When a live article's JATS has no corresponding-author address but has a DOI, the worker asks Crossref for the publisher page and, only on a host the tenant approved, fetches robots.txt and the page and parses it in the network-none parser. One page record per article; a retried attempt does not ask again. Off unless the worker configuration names the operator contact and the publisher hosts.
- Migration `0034_live_page_lease`: live attempts may hold a 180 s lease (owner decision L2); the worker can read its own tenant's approved publisher hosts.
- Contacts found on the page do not reach review or the export yet (work package 4).

## Landing pages parsed in the sandbox (WP-2.3, document 98 work package 2)

- Publisher landing pages are now parsed by the same network-none parser container as JATS (`parse-spool`), not in the worker. The worker sends the page bytes with its URL and digest and accepts only a matching answer. Not yet called by jobs; nothing is fetched.

## User-Agent names AuthorRelay (document 98, decision L1)

- Outgoing requests now identify the product as AuthorRelay: the publisher and Europe PMC User-Agent, the robots.txt token and the PubMed `tool` value. The operator contact address the owner chose is configured as a secret on the owner's PC and is not in the repository.

## Landing-page record per article (WP-2.3, document 98 work package 1)

- Migration `0033_article_page_observations`: one record per live article of the landing page that was looked at, kept only from the article's own work lease, on a host approved for that tenant, with each address inside its evidence excerpt. Records cannot be changed and expire with the article. Not yet written by jobs; nothing is fetched.
- The packaging check now allows up to 128 migrations in the chain (it stopped at 32).

## Crossref finds each article's publisher page (WP-2.3, owner decision 2026-12-09)

- `api.crossref.org` is on the egress proxy allow list. The landing-page step reads the publisher's page link from Crossref and fetches it only through the tenant's approved hosts, robots.txt and pace rules. Tested with replayed replies; not yet used by live jobs.

## Publisher page gateway (WP-2.3 follow-up)

- The landing-page step can now be built for one tenant: only hosts approved for that tenant and on the owner-approved proxy list, with robots.txt, the per-host pace and the stop rules, through the egress proxy with no redirects followed. Tested with replayed replies; not yet used by jobs.

## Publisher host approvals stored per tenant (WP-2.4 follow-up)

- Migration `0032_publisher_host_approvals`: a member requests a publisher host for their organisation and an owner or admin approves or revokes it; the database repeats the role and transition checks and keeps each tenant's rows private. New routes list, request, approve and revoke. Nothing is fetched and the proxy allow list is unchanged.

## Scholarly API connectors (WP-2.1, partial)

- PubMed, OpenAlex, Crossref and Unpaywall clients that accept only typed request shapes, keep their own pace and daily budget, pause on 429/503 (honouring `Retry-After`) and stop on 401/403. Tested with recorded synthetic replies only; no host enabled and no key configured.

## Live Europe PMC jobs from the operator API and screens (WP-1.5d-8, partial)

- Planning, starting and following a job now work with production settings that name the owner-approved live Europe PMC source, not only in fixture test mode. The keyword wizard offers "Europe PMC · live Open Access" when the catalog marks it live and enabled. SQL still admits live work only for an enabled tenant with an approved live policy; a second tenant can neither see nor start the first tenant's job.

## Wait longer for Europe PMC (WP-1.5d-7, partial)

- Live requests may take 70 s (Europe PMC often took 25 to 33 s to start answering and 4 of 10 requests timed out at 45 s). After a "busy" reply (429 or 503) the source pauses at least 10 s and the next request waits it out instead of failing a try. Parse wait 20 s. The whole attempt still fits its 120 s lease.

## Live attempt time budget and diagnostics (WP-1.5d-6, partial)

- Found by the owner's live run (5 articles: 1 contact for review, 2 without contact, 2 failed after 3 attempts): a live attempt could outlast its 30 s execution lease (60 s request deadline plus 60 s parser wait), so slow answers were fetched, discarded and fetched again. Live attempts now use a 120 s lease, a 45 s request deadline and a 45 s parser wait. The worker writes one line per live request (timings, status, outcome) and one per failed attempt (error class and reason code), with no URL, query or content.

## Publisher lists live Europe PMC work (WP-1.5d-5, partial)

- Fix found by the owner's first live run: the publisher's pending-work query (`service_pending`) filtered out every live job, because its live check needs a tenant context that the listing never has, so the job stayed queued and no request was made. Migration `0031_publisher_live_listing` gives the listing two private helpers with the same live conditions minus that caller check (no login can call them); claims and execution still require the tenant context. The live acceptance test now runs the real publisher through a disposable broker.

## Owner-run live acceptance job (WP-1.5d-4, partial)

- `live-acceptance` (profile `production-provision`) runs one small live Europe PMC job for a live tenant with the administrator login: tenant enablement, a short owner session (revoked on exit), a live policy that keeps evidence excerpts, and one planned and started job; counts only. Fix: a live job can now be delegated to `worker-service`; the Python binding allowed only synthetic fixture start URLs, and migration `0030_live_service_delegation` widens SQL `service_delegation_current` to enabled live tenants. The source policy propose and approve steps are shared functions used by the API and this command.

## Live Europe PMC in the production worker (WP-1.5d-3, partial)

- The production worker composes the live Europe PMC gateway (Compose egress proxy, one shared throttle, approval renewed before expiry) and parses full text in a separate network-none `parse-spool` container through a private shared volume; the worker gets no Docker access. Worker configuration gains fixed `egress_proxy` and `parser_spool` values, required exactly for a live worker, and `provision tenant --live-source` writes them. Fix: `provision tenant --live-source` failed on the strict model before this change. No live request was made.

## Live Europe PMC planning in the durable path (WP-1.5d-2, partial)

- Durable-path constructors accept fixture test mode or an owner-approved live source in production; a closed live policy shape; keyword jobs for `europe-pmc-live` plan the exact Europe PMC search URL and are admitted only for an enabled tenant with its own approved live policy. Live JATS retention: `retain_live_jats` binds a parse to the exact `fullTextXML` URL and the fetch-time digest, `commit_jats` accepts it only under `europe-pmc-live`, and the isolated JATS parser accepts the live configuration. Live executor: `LiveEuropePmcJourney` runs live search pages and full-text articles in the durable job path through the injected live gateway, and results and exports accept `europe-pmc-live`. The production worker composition and a durable live run are not in this change.

## Installed-operator login wait (WP-CI part 2b)

- The installed browser journey waits for the sign-in callback response, then gives the callback document its own 30 s bound to load the app; the other login steps keep the 10 s budget. Owner decision 2026-12-06.

## D2 publisher hosts in the egress allowlist (WP-2.4 follow-up)

- `deploy/compose/egress-proxy/approved-publisher-hosts.txt` lists the four hosts approved in D2 (owner, 2026-12-06): `bg.copernicus.org`, `journals.plos.org`, `www.beilstein-journals.org`, `www.scielo.br`; `allowlist.txt` regenerated (five hosts with `www.ebi.ac.uk`).
- The pinned allowlist tests now hold exactly those five hosts; `www.mdpi.com` and `peerj.com` (conditional) and the refused hosts stay absent. A tenant still needs its own per-tenant approval before any publisher page is fetched. No live request was made.

## Publisher host policy (WP-2.4)

- `fetching/publisher_policy.py`: per-tenant host approval, robots.txt cache, per-host throttle (2 s or `Crawl-delay`), stop on 401/403, repeated 429 or challenge page; fixtures only.
- Document 97: starter list of 15 open-access publisher hosts with robots.txt and terms notes, for owner decision D2. No host enabled.
- D2 (owner, 2026-12-06) recorded in documents 19 and 97; a redirect to `idp.nature.com` or any identity/login page now stops the host (`identity_redirect`).
- Fix: `discovery/live_run.execute` and `discovery/affiliation_experiment.execute` now pass their injected clock to the Europe PMC gateway. The gateway had checked the one-day approval against the wall clock, so `test_live_run.py` and `test_affiliation_experiment.py` (fixed at 2026-12-05 09:00 UTC) started failing on `main` at 2026-12-06 09:00 UTC with `live_source_approval_invalid`.

## Email resolution ladder (WP-2.3)

- `discovery/email_ladder.py`: per-article ladder JATS → PubMed affiliation → landing page → PDF (isolated parser), stopping at the first corresponding-author address with verbatim evidence; requests counted per step; fixtures only.
- PubMed "Electronic address" contacts are not corresponding by default (reason `affiliation_email_unconfirmed`; WP-1.5a measured about a quarter on the wrong person); the ladder continues to the landing page and PDF and promotes the address only when that evidence shows it as corresponding (owner review, 2026-12-06).

## Manual fallback for blocked articles (WP-2.6)

- `discovery/manual_fallback.py`: list blocked articles with their known links; documents dropped by the operator complete them through the existing document intake and join the same job's export; fixtures only.

## Link mode classification and expansion (WP-2.5)

- `discovery/link_mode.py`: classify a pasted URL (article, issue page, search page, PDF; unapproved host → request approval) and expand listing pages to same-host article links within a cap; fixtures only.

## Discovery merge and order (WP-2.2)

- `discovery/merge.py`: merge works across sources by DOI, PMCID, then normalised title plus year, never across conflicting identifiers; newest first inside the year range. Used by the all-sources discovery.

## Live Europe PMC admission fences (WP-1.5d-1)

- Migration `0029_live_europe_pmc`: live catalog row `europe-pmc-live` (www.ebi.ac.uk only), owner-written `tenant_live_sources`, and admission helpers; every fixture fence widened to also admit live work for an enabled tenant with an approved live policy and an exact Europe PMC REST URL. Enabled for no tenant.
- Source catalog API lists a live source only to a tenant enabled for it.
- `live_source_enabled`, `live_source_admitted` and `live_open_access_document` answer only about the caller's own tenant (new `live_caller_tenant`: a runtime session for that organization, or a selected worker/publisher service context for it); asked about another organization they return false or no document (owner review, 2026-12-06).

## Compose production profile (WP-1.5e)

- `deploy/compose/compose.production.yaml`: `migrate`, `api`, `ingress`, `worker-service`, `publisher`, one-off `provision` and `bootstrap`; Docker secrets from a folder outside the repository; application containers on `em-internal` only, with the `ingress` TCP relay as the one published port (`127.0.0.1:8443`).
- `runtime/provision.py` (logins, service principals, 0600 configuration files), `runtime/publisher_loop.py` (`publish-loop`), `runtime/tcp_relay.py`; `scripts/deploy/local_ca.py` (decision P1).
- `app.Dockerfile`: web build stage (digest-pinned Node) copied to `static-web`.

## Production identity: OIDC adapter and owner bootstrap (WP-1.5c)

- `identity/issuer.py`: generic OIDC adapter for the owner's own client (D8): pinned discovery, rotating JWKS keys (rate-limited refresh), confidential code + PKCE exchange.
- `identity/egress_http.py`: identity requests through the egress proxy (approved hosts only, no redirects).
- `runtime/production_api.py`: closed `ProductionAPI`, production composition and listener; `Foundation.router` accepts the production profile only with the reviewed adapter.
- `runtime/identity_bootstrap.py`: one-time owner registration (identity, organisation, owner membership, audit event).
- Identity hosts are not on the egress allowlist yet (owner decision, gate 1c).

## Production service configuration (WP-1.5b)

- `runtime/production_config.py`: closed `ProductionServiceConfig` for worker, publisher and reconciler (Compose service names `postgres`/`rabbitmq` only, explicit `internal_network_plaintext`, queue `em-<organization hex>`, closed `live_sources` with an owner approval reference). The test runtime models are unchanged.
- `config.Settings`: `live_sources` and `live_approval_reference` (production only, never from the environment).
- `runtime/entrypoint.py`: selects the configuration model by its `environment`; the production API stays refused until WP-1.5c.

## CI: backend tests split into two parallel jobs (WP-CI)

- The general backend partition runs as `backend_a` and `backend_b`, split at a fixed point in the sorted test file paths (`services/backend/tests/test_pr`; about 484 s and 471 s on a normal runner, against 962 s as one job). Each half keeps the unchanged 1,200 s wrapper budget, the same services, roles and requirements. Receipts (schema 2) carry the combined backend manifest and its pinned complement, so the join still proves the partitions are exactly the full collection; the join requires all five jobs. The 1,200 s limit is not raised.

## Europe PMC concurrency 3 and affiliation-text experiment (WP-1.5a)

- Gate 1c: `live_run --concurrency` defaults to 1 again (3 only when configured); the affiliation experiment stays a report tool, not a ladder step.
- `sources/europepmc_live.py`: `SourceThrottle` allows up to 3 requests in flight with starts at least 1 s apart and falls back to 1 on any 429/503 or a TTFB median rise above 50 % over the first 20 requests; a source back-off is waited out (at most 120 s per run) or ends the run cleanly (`source_backoff`, `source_stopped`).
- `discovery/openaccess_orchestrator.py`: ordered prefetch; a rate-limited search page is retried once; `live_run --concurrency` and a `backoff` summary.
- `discovery/affiliation_experiment.py`: report-only comparison of affiliation-text addresses (`resultType=core`) with JATS contacts; the extraction ladder is unchanged. Counts-only reports in `reports/wp-1.5a-*.json`.

## Production service profile design (WP-1.4 item 3)

- Document 96: design for an explicit production profile (`api`, `worker`, `publisher`, `migrate`) beside the unchanged test runtime, approved at gate 1b with decisions D8 (own Google OAuth client through a generic OIDC adapter) and P1–P3. Design only; no code.

## Live latency, connection reuse and paging (WP-1.4 item 2)

- `fetching/egress.py`: per-request `RequestTiming` (CONNECT, TLS, time to first byte, body, total, reuse) and one kept TLS tunnel per host (HTTP/1.1 keep-alive only, 30 s idle limit, stale tunnel replaced once, fresh requests never retried).
- `discovery/openaccess_orchestrator.discover_europe_pmc_until`: follows `cursorMark` pages until N contacts, an article ceiling or the end of the window.
- `discovery/live_run.py`: `--target-contacts`, `--max-articles`, `seconds_to_contacts` milestones, timing summary and a Timings sheet; counts-only report `reports/wp-1.4-europe-pmc-latency-2026-12-05.json`.

## Installed acceptance publisher retries transient claim refusals (WP-1.4 item 4)

- `scripts/isolation/test_installed_operator_acceptance.py` and `test_installed_xml_acceptance.py`: the background publisher retries a `publish-once` claim refusal with SQLSTATE 55P03, 40P01 or 40001 on its next pass (at most 25 in a row) instead of stopping, as the runtime contract expects. Root cause of the recurring `export_preview` ready-wait `TimeoutError`. Other failures still stop the publisher and fail the test.

## Egress proxy hardening (WP-1.4 item 6)

- Squid from Ubuntu's stable image (`ubuntu/squid:7.2-26.04_stable`, Squid 7.7), digest-pinned; acceptance report records `squid-gnutls -v`.
- `blocked_dst` gains `::/128`, `2001::/32` (Teredo) and `2002::/16` (6to4), with acceptance probes and a public IPv6 control; `host_verify_strict` comment corrected.

## Live Europe PMC keyword run (WP-1.3)

- `discovery/live_run.py`: `python -m emailmonitor.discovery.live_run` runs one live Europe PMC keyword search for a flagged tenant through the egress proxy and writes a formula-safe XLSX outside the repository; `test_live_run.py`; runbook section in document 95; counts-only report `reports/wp-1.3-europe-pmc-live-run-2026-12-05.json`.

## Production transport through the egress proxy (WP-1.2)

- `fetching/egress.py`: `EgressProxyTransport` implements the `ProtectedTransport` port through the egress proxy with end-to-end TLS, approved-host check before any socket, no redirects, bounded headers/body/deadline, chunked framing, no compression and per-operation media types; `europe_pmc_transport()` composes it from `EM_EGRESS_PROXY`. Closes the production-transport blocker of 2026-11-21.
- `test_egress_transport.py`: proxy-routed fetch (identity and chunked), off-allowlist host, proxy refusal, redirects (off-host, on-host, private), oversized declared and chunked bodies, compression and framing, media type, wrong-host and untrusted certificates, deadline, header size, Retry-After, environment proxy ignored, strict proxy configuration, Europe PMC gateway over the transport.
- Distinct refusal reasons for a timeout (`egress_deadline_exceeded`), a tunnel closed before any reply (`egress_no_response`) and a body cut short (`egress_response_truncated`), from the WP-1.3 live run.

## Compose deployment with egress proxy (WP-1.1)

- `deploy/compose/`: profiles `local` and `server`; internal application network with no route out; Squid egress proxy (HTTPS CONNECT only, exact-name allowlist, IP literals refused, private/loopback/link-local/metadata destinations refused after resolution, no published ports, host-and-port-only logging); PostgreSQL and RabbitMQ at the CI digests; app image `deploy/compose/app.Dockerfile`; parser container without network.
- `scripts/deploy/generate_egress_allowlist.py` (allowlist from approved sources and publisher hosts), `scripts/deploy/egress_acceptance.py` and `egress_probe.py` (proof from inside the running app container), `scripts/local-up.ps1`, `tests/test_egress_deployment.py`, runbook document 95.

## Revised scope baseline (WP-0.2)

- Record the owner decisions of 2026-12-05 ([document 93](docs/93-revised-scope-and-requirements.md)) and the build plan ([document 94](docs/94-build-plan-claude-code.md)); add `CLAUDE.md`.
- Charter, AGENTS.md, documents 18 and 90: Reach (governed sending) and Monitor (reply triage) become modules behind their own gates; publisher landing pages and PDFs on approved hosts are in scope; live access only through the egress proxy. The unchanged safety invariants (no guessed addresses, evidence, no CAPTCHA/login/paywall/robots bypass, no rotation, tenant isolation, untrusted content) are kept word for word or tightened.
- Document 19: 2026-12-05 decisions, safe defaults for D1–D7. Document 93 gains section 3a (NR-D01–D03, deployment and operation). Document 16: one backlog row per work package WP-0.1–WP-7.3. Document 22 and README: current status.

## Open Access truthful pipeline — local candidate

- OA-012: rebuild the Open Access orchestrator so every contact comes from its own article's full text, with per-work outcomes (`contacts_observed`, `no_contact`, `full_text_unavailable`, `excluded_by_filter`, `failed`), deterministic contact IDs, role filters, suppression by address/domain, and no defaulted DOI, year, ORCID or role. JATS parser v2: document-order text, association basis per address, initials/name disambiguation of shared notes, mailto/ext-link addresses, correspondence footnotes, DTD internal subset/entity refusal. See [document 88](docs/88-open-access-pipeline.md).
- OA-013: Europe PMC search planner/parser and fixture gateway for keyword and exact-DOI to PMCID resolution. Offline only; no live transport.
- OA-014/015/016: single-document intake for operator-supplied landing pages (Highwire `citation_*` meta and correspondence mailto blocks), text-layer PDFs and JATS XML, sharing one contact builder with eligibility and suppression; preview raw-body upload endpoint. Nothing is fetched or decoded; grouped/wrapped/obfuscated addresses are review notes.
- OA-017/018/019: researcher profiles (address grouping, valid-ORCID linking only, conflict flags), role-account review reason, and Lemlist/HubSpot/evidence/researchers export presets. Formula-unsafe rows are now withheld and counted instead of failing the whole Open Access export; values are never rewritten.
- OA-020: "Open Access" workspace screen (search, document upload, researchers, exports). The preview server no longer advertises `live_sources_enabled: true`; nothing live exists.
- OA-021: merged multi-source discovery with per-source error isolation and article license classification.
- OA-022: generated Open Access response contracts and examples with a drift test.
- Independent review fixes: label-decided address attribution (no wrong-person assignment), no absorption of shared-note addresses, no role from contrib emails or plain e-mail lists, linear-time address finding and HTML link handling, per-article failure isolation, correct multi-source group merging, ORCID linking only via structural associations, researchers CSV withholding, host-checked license classes. See document 88.
- OA-023: association strength per contact and a "markup only" export option for highest-precision outreach lists.
- OA-024: offline batch command line for a folder of supplied documents.
- OA-030 (local candidate): Europe PMC becomes its own fixture-only `europe-pmc` catalog source (migration 0028, forward-only); job/article fences derive the source from the row, results and exports name one source per request (default synthetic-publisher, unchanged), source suppression per source. See document 92.
- OA-029: Open Access JATS results persist in the durable job, review and export model (migration 0027, sandboxed JATS parse, `jats_xml` guard branch, no automatic acceptance); reviewed contacts and exports carry the article licence class; fixture DOIs moved to the reserved 10.5555 prefix.
- OA-028: Europe PMC live limit of 1 request/s with concurrency 1 (separate from the unchanged 5 s fixture policy) and raw full-text retention fixed at 0 hours in the approval record; merge target, database approach and production-transport blocker recorded.
- OA-027 (partial): Europe PMC live connector behind an injected protected-transport port, exact search URL grammar, approval record, throttle, back-off/stop, Europe-PMC-only composition; tested over recorded synthetic responses, no network path exists yet.
- OA-026: per-contact article licence class with non-blocking `license_unknown` / `license_not_creative_commons` reasons and a licence column in every export preset (owner decision: allow but flag).
- OA-025: seeded parser fuzz invariants and a synthetic association benchmark; it found and fixed a sole-corresponding-author over-attribution and unreported consortium-member addresses.
- Third review fixes: titles never read as initials, roles only from correspondence wording or markup (no spread from shared e-mail footnotes), no altered PDF addresses (NFC, superscript/symbol edges, wrapped-address suppression), exact HTML link positions and name-text links, Nature-style initials, bounded windows and single processing of nested notes; benchmark extended to 16 documents.
- Fourth review fixes: broader e-mail-clause and sentence rule for roles (Wiley/PNAS layouts still recognised), typesetting characters reject tokens, PDF wraps in both directions with boundary-preserving suppression, verified HTML link spans, capitalised given names and name-like middle tokens, mixed-case domains kept; benchmark 18 documents.
- Fifth review: restore valid results the fourth-round rules had lost (abbreviations, hyphenated inline labels, "Email" link text, "Courriel", name particles, PDF lines ending in numbers/abbreviations or followed by section numbers).
- Second review fixes: shared attribution module (no sliced non-ASCII addresses, person-form matching instead of bare surnames, list-direction detection, no role from e-mail tags/lines), bounded HTML block text and linear JATS/intake scans.
- Service package gets an explicit 384-entry cap (the shared 256 cap blocked the backend and installed-operator CI gates since the first OA commit).
- Remove Google Fonts (`index.html` links and a CSS `@import`) added in 45da184: the UI must make no third-party requests (operator IP leakage, egress policy, production CSP `style-src 'self'`), and the cross-origin stylesheet made the isolated keyboard UI capture guard refuse every capture. A test now forbids remote assets.
- Restore the web pnpm lockfile (v9) that an earlier commit downgraded to v6, which broke the dependency-inventory gate.

## Local sibling-Draft integration candidate

- Reconcile current-scoped review history, selected-job deletion staging and saved-draft plan/launch UI on the PR67 source. No server authority, migration, live source or actual deletion change. See [integration scope](docs/87-sibling-integration.md); real SQL and hosted browser/full acceptance remain pending.

## Contact article details — local candidate

- Open current-authorized retained date text, journal, DOI and citations from a
  selected contact without entering review; hide stale or malformed results.
- Replace the unconditional unobserved-date label. No source filtering, new
  authority or migration is introduced; hosted browser acceptance is pending.

## Retained observation reuse — local candidate, acceptance pending

- Add explicitly selected, fixture-only retained reuse with source-bound XML/PDF support proposed in migration 0026, original-time provenance and independent target review. Unsupported inputs and production-mode requests refuse; no live acquisition is enabled.
- Use the existing source execution-read fence for retained item checks without a runtime table grant. Actual source-bound SQL, lifecycle, export, service, broker, installed and hosted acceptance remains required. See [reuse decisions](docs/82-evidence-date-reuse-decisions.md).

## Retained date-text precision candidate

- Display precision recognized from each current-authorized retained date fact while preserving exact text and citations. Partial or invalid text does not acquire a fabricated day, and source filtering remains unsupported. See [date decisions](docs/82-evidence-date-reuse-decisions.md).

## Connected operator lifecycle acceptance candidate

- Add fixture-only confirmed cancellation, retained review/export, continuation and original-message worker-redelivery acceptance; no runtime authority or migration change. See [scope](docs/74-connected-operator-lifecycle.md).

## Accepted-results selection handoff

- Local candidate: existing registered source selection from keyword planning through retained results and explicit export; no new source authority. See [scope and compatibility](docs/73-retained-source-selection.md).

- Connect Review to accepted Contacts and explicitly seeded export preview/create.
- Preserve supported selectors, reject incomplete or nonaccepted handoffs, and fence late previews.
- Add SQL artifact membership and authored installed keyboard acceptance; no migration or authority changes.

## 2026-10-25 — Evidence selection survives close-event loss

- Clear evidence selection once during an explicit close or successful review, before action refresh can unmount the queued native close event.
- Preserve native Escape handling, refused-review behavior and current-authorized opener/fallback focus checks; add deterministic lost-event and duplicate-event regressions.

## 2026-10-25 — Evidence close-event synchronization

- Wait for the exact evidence dialog's React removal before the unchanged opener-focus assertion; native hidden precedes focus restoration in the observed browser trace.
- Preserve installed evidence-action phases and the existing fixed keyboard-limit snapshot on failure, without sensitive payload capture or changed keyboard limits.

## 2026-10-25 — Hosted workload balance and focus evidence

- Move 78 measured SQL/broker cases to the existing SQL partition without changing suite coverage or deadlines.
- Add bounded, fixed-category evidence-dialog close/focus diagnostics while preserving keyboard actions and focus assertions.

## 2026-10-25 — Authored PDF acceptance scheduling

- Balance 70 exact PDF cases into the existing SQL partition, preserving the complete disjoint suite, mandatory receipts and all deadlines.

## 2026-10-24 — Isolated execution receipt lock candidate

- Add forward migration 0017 for receipt-only shared job locking; retain control fences, authority predicates, outbox transitions and publication ordering.
- Add actual SQL concurrency, refusal, duplicate and rollback checks. This candidate is not published; source-policy serialization and complete lifecycle interleavings remain explicitly unproven.

## 2026-10-24 — Owned terminal replay/render synchronization

- Synchronize the no-contact content inspection with the exact job's terminal replay consumption, matching generation/progress, and current request-owned outcome render.
- Add deterministic stale/incomplete-correlation coverage and a separate hosted delayed-replay invalidation proof, preserving the single primary opening, lifecycle assertions and existing deadlines.

## 2026-10-24 — Owned browser checkpoint timing

- Record bounded host-monotonic arrival-time buckets for existing fixed browser-isolation checkpoints on success and deadline failure.
- Preserve browser actions, mediation, budgets, assertions and cleanup; arrival times do not imply exact guest execution timing.

## 2026-10-24 — Owned installed export diagnostics

- Add failure-only fixed export-step and synthetic publisher/export/outbox observations to the installed XML acceptance harness.
- Preserve runtime behavior, refusals, deadlines, assertions and owned cleanup; no migration or grant changes.

## 2026-10-23 — Retained article filters candidate

- Add exact retained job/item selection across Contacts, Review, outcomes and export tables.
- Add outcomes-only candidate-presence filtering with current retained binding and unchanged defaults.
- Restore evidence-dialog focus to the current authorized opener after refresh, preserving stale-response guards.
- Capture immutable filtered-export authority without widening worker job/batch reads; preserve legacy requests and snapshots.
- Schedule the 29 exact retained-filter SQL cases beside the unchanged outcome traversal in the existing SQL job, preserving complete collection/execution proofs and budgets.
- Add bounded synthetic browser admission-timing diagnostics while preserving the existing HTTP receipt-gap assertion and cleanup.
- Add temporary fixed-code entitlement diagnostics to the owned operator fixture, preserving refusals and restoring the original SQL function; distinguish observation content from initial-focus failures with fixed checkpoints.
- Distinguish organization-switch keyboard steps and capture value-free focus state only after the unchanged traversal limit fails.
- Identify evidence-review actions and callback delivery progress using fixed failure diagnostics without changing keyboard or login controls.
- Observe bounded, value-free dialog and request-owned opener transitions when the existing article-quality content assertion fails.
- Add forward-only migration 0016, SQL/service/operator acceptance and [scope](docs/69-retained-article-filters.md); hosted evidence remains pending.

## 2026-10-22 — Retained job outcome investigation candidate

- Add job-scoped Article outcomes pagination and retained observation quality even without contact candidates.
- Separate whole-job progress, page counts and first-100 execution diagnostics; link existing scoped Contacts/review.
- Require a separate hosted 104-outcome SQL test plus complete backend complement, with matched collection/execution receipts and unchanged per-job budgets.
- Preserve lifecycle and authorization; no backend migration or grant change. See [scope](docs/68-retained-job-outcome-investigation.md).

## 2026-10-22 — Closed synthetic service restore candidate

- Add a separate bounded service-principal/delegation/audit restore seal and refusal tests.
- Preserve immutable deadlines, current privacy and export state, role/schema controls and legacy refusal.
- Keep the owned synthetic target closed; actual acceptance remains pending in the [report](reports/em017-service-restore-validation.md).

## 2026-10-20 — Retained article-quality review candidate

- Add a current-authorized article-quality read view and evidence-drawer warnings for retained parser reasons.
- Keep missing affiliations unobserved after author-email review, with no attribution or parser association changes.
- Preserve Bundle persistence/replay and exports; add synthetic SQL/API/browser coverage. See [scope](docs/65-observation-quality-review.md).

## 2026-10-20 — One scoped Elsevier sample validation candidate

- Add a dedicated initial-event, exact-PR/branch/head-bound runner for one approved immutable CC BY 3.0 article representation.
- Reuse private admission and the existing owned network-none parser artifact; restrict acquisition, output and cleanup without changing the seven synthetic gates.
- Record scoped rights evidence, legacy wording, attribution and one-attempt limits. Actual real-sample execution remains pending; see [validation](reports/elsevier-one-sample-validation.md).

## 2026-10-20 — Private offline sample admission candidate

- Prepare bounded provenance/rights-based one-file admission through an explicitly private isolated parser entry.
- Retain synthetic defaults and public synthetic regressions; restrict evaluation summaries to fixed categories and counts.
- Actual real-sample rights and Docker execution remain gated. See [validation](reports/private-sample-admission-validation.md).

## 2026-10-18 — Combined fixture operator demonstration candidate

- Add a separate keyword demonstration covering both fixture pages, duplicate suppression, static and tooltip evidence, no-contact results, review and exports.
- Extend tenant-negative acceptance and separately verify accepted-contact subprocess crash/replay without duplicate effects or accounting.
- Preserve existing cases and isolation; see [validation](reports/operator-combined-fixture-validation.md).

## 2026-10-18 — Synthetic tooltip normal-worker operator candidate

- Add explicit closed browser policy/job opt-in for the existing synthetic tooltip.
- Compose the existing protected browser through ordinary claimed Celery work with current authority, replay and owned cleanup.
- Add separate actual keyboard review/export acceptance while preserving original cases and deadlines. See [validation](reports/operator-tooltip-validation.md).

## 2026-10-18 — Direct controlled XML URL operator candidate

- Exercise the existing exact catalog article-URL input through separate keyboard source review, registered worker, protected acquisition, isolated parsing, review and exports.
- Require one article and no search/unrelated article work; preserve original keyword/static journeys and all controls.
- Clarify exact synthetic inputs and worker/policy prerequisites. See [validation](reports/operator-direct-url-validation.md).

## 2026-10-18 — Operator synthetic policy integration candidate

- Add explicit closed HTML/XML policy proposals to Sources with unchanged HTML defaults and separate current-record approval.
- Start controlled provider acceptance without a host-created policy; require keyboard proposal/approval and durable policy/audit evidence before normal-worker extraction/review/export.
- Add frontend and real SQL governance regression coverage. See [validation](reports/operator-xml-policy-validation.md).

## 2026-10-16 — EM-017c isolated XML worker packaging candidate

- Prepare an independently reproducible, explicitly synthetic-only artifact for the existing XML worker, with an allowlisted source closure and no embedded fixture assets.
- Preserve the existing command/protocol/isolation and metadata image; require actual two-build, network-none and stdin/refusal evidence. See [validation](reports/em017c-validation.md).

## 2026-10-16 — Bounded popup failure evidence candidate

- Preserve the original missing-popup CI failure and its unchanged successful repeat without claiming a cause fix.
- Add failure-only, fixed-category synthetic child-target evidence under one bounded read-only CDP budget; keep the original three-second completion gate and sticky failure.
- Add adversarial non-disclosure and late-event regressions without changing isolation, permissions or dependencies. See [validation](reports/browser-popup-evidence-validation.md).

## 2026-10-16 — EM-WARN-01 test assembly compatibility candidate

- Reproduce the pinned FastAPI/Python warning-context interleaving through actual application construction in isolated no-database probes.
- Prepare independent apps serially in the owner-removal SQL race test; retain concurrent authenticated requests, barrier, cleanup and one-success/one-conflict acceptance.
- Add three-alias serial/interleaved controls without changing runtime behavior, dependencies or warning suppression. See [evidence](reports/em-warn01-validation.md).

## 2026-10-15 — Opt-in bounded worker failure evidence

- Retain closed phase/class/reason categories from the scoped Celery failure signal in later cumulative UI diagnostic snapshots, with exact known FetchDenied reasons and conservative unknown/wrapper handling.
- Preserve default-off activation, strict parser and output caps, task returns/errors and all runtime controls; publish no raw worker logs or exception data.
- Retain PR28's successful corrected application/connected controlled proof and separate actual UI failure. Historical cause and next-head acceptance remain open.

## 2026-10-15 — EM-015f controlled provider keyword-to-export candidate

- Join native PUT keyword discovery, registry-bound DOI/PII FULL retrieval, actual isolated XML parsing and the same tenant persistence/review/CSV/XLSX services through a trusted durable composition.
- Preserve separate synthetic source authorization and canonical API provenance, real SQL source accounting, current authority, conservative evidence and no-refetch recovery.
- Add forward-only migration0013 with exact controlled routes and latest lifecycle/lease/privacy fences, plus required dual-stack actual journey/cap/race acceptance under the unchanged topology.
- Keep original fixture flows and all real-source entitlement, credential, live admission/egress and production activation gates explicit. See [runbook51](docs/51-controlled-provider-journey.md) and [evidence](reports/em015f-validation.md).

## 2026-10-15 — EM-015e controlled executable provider gateway candidate

- Execute canonical native PUT search and GET XML through the existing shared protected DNS/literal-peer/TLS boundary in explicit test composition.
- Add opaque dispatch-scoped credential resolution, bounded current-authority-checked streaming and once-only cleanup without real credential storage or live activation.
- Require actual controlled IPv4/IPv6 HTTPS→network-none XML parsing and refusal/race cases; retain unchanged network/isolation/source/schema controls and explicit remaining production blockers.

## 2026-10-15 — EM-015d disabled provider-binding prerequisite

- Rebuild closed ScienceDirect search/article request plans and compare full trusted dispatch scope before consuming bounded supplied response bytes; reuse existing hop planning and refuse all redirects/retries.
- Generalize the existing network-none XML worker with a bounded versioned identifier/digest/profile input frame, preserving fixed synthetic retention and tenant-service guards.
- Add stream/scope/protocol refusal regressions and required actual generalized-container checks; preserve explicit unimplemented live acquisition/admission and unchanged source/security/schema controls.

## 2026-10-15 — Bounded owned-test cleanup and stage diagnostics

- Guarantee once-only fixture-a held-response release and bounded future collection inside executor cleanup, preserving original failures and current control limits.
- Add fixed before/after route-registration markers and pure failure/cancellation/poisoned-channel regressions.
- Preserve PR23 first-failure and same-head-retry evidence; UI, browser-registration and admission stall causes remain unproven. No runtime/XML/security changes or reliability claim.

## 2026-10-14 — EM-017b partial metadata packaging prerequisite

- Add explicit fixture-free metadata library packaging, separate deterministic migration/static/schema/notice archives and evaluated locked-runtime manifests using existing image/dependency pins.
- Add two-uncached-build/network-none prerequisite CI with owned resource reconciliation and pure artifact/profile/import regressions; actual gates remain pending.
- Preserve all synthetic foundation behavior, production refusal and unresolved live/staging/release/EM-WARN-01/UI-cause gates. This is not a working extraction runtime or deployment.

## 2026-10-14 — EM-017a partial synthetic restore candidate

- Add guarded same-version disposable PostgreSQL dump/restore exercise and private current-authority replay before runtime access
- Require physical no-resurrection, two-tenant RLS/artifact/hash/accounting checks and broker reconstruction from durable identifiers
- Preserve exact prior EM-014 gate closure, current isolation controls and historical warning; actual restore CI remains pending
- Keep full staging/deployment/RPO/RTO and real-source permissions outside this partial slice

## 2026-10-13 — EM-014 scoped synthetic lifecycle foundation verified in Draft

- Independently reconcile reviewed head/merge/tree and all six authoritative full job logs
- Verify1386/no-skip application,30 lifecycle SQL/one real-broker tick, controlled14 deletion-before-release and actual keyboardUI1/private export
- Preserve source/fixture/HTTP/driver/search correction history, disclosed alias-batch_id warning, synthetic exclusions and checkpoint-own gates
- Keep EM-015 dependent on genuine publisher/source permission inputs; no live access, real purge, external support, merge or production enablement

## 2026-10-13 — EM-014 synthetic lifecycle candidate

- Close independently verified EM-013 own-gate dependency and preserve unresolved historical warning/flakiness
- Add private privacy/retention/tombstone fences, staged disposable-content purge and artifact invalidation
- Add bounded identifier-only sweep/replay and audited existing-member expiring metadata support
- Require independent review and actual SQL/broker/deletion-before-release plus all six exact-head gates; acceptance remains pending

## 2026-10-13 — EM-013 scoped synthetic admission foundation verified in Draft

- Independently reconcile exact reviewed head/merge/tree and six full authoritative job logs
- Verify1267/no-skip application, controlled13 shared-source/cross-tenant progress, actual keyboard configuration/usage and retained browser/parser boundaries
- Preserve lease/time/SQL/composition/count correction history, unresolved warning/route-error causes, Draft limits and checkpoint-own gates before EM-014

## 2026-10-13 — EM-013 synthetic admission candidate

- Add forward-only migration0010 for current/captured entitlements, private fair admission, source buckets and once-per-root-job/article reservations/settlement
- Route supported discovery/article/export work through separate owned queues; protected HTTP/browser hops use actual server-owned admission before DNS/TLS
- Add owner configuration, literal branding, metadata-only support references and truthful operational usage with current authority and tenant isolation
- Add required real SQL/broker/source-contention/keyboard regressions; all acceptance remains pending independent exact-tree review and actual six-job CI

# Changelog

## 2026-10-13 — EM-012 scoped synthetic operator foundation verified in Draft

- Independently reconcile exact reviewed head/merge/tree and all six authoritative full job logs
- Verify1132/no-skip application, actual keyboard UI/PG/broker/export and controlled12/browser/parser/docs; disclose alias-body warning
- Preserve SSE, native-dialog and bounded RPC correction history, Draft/unmerged/live-production limits and checkpoint-own gates before EM-013

## 2026-10-13 — EM-012 synthetic operator UI candidate

- Connect actual React screens to current-authorized tenant APIs with scoped abort/replay isolation and truthful unsupported states
- Add existing-authority session reload, owner profile, bounded usage/audit and server export preview/optional field selection in forward migration0009
- Add restrictive keyboard CI over actual assets/ASGI/PostgreSQL/broker workers using unchanged approved network-none Chromium settings
- Require independent review and six actual exact-head gates; preserve Draft/unmerged, live/provider/deployment and product limits

## 2026-10-13 — EM-011 scoped synthetic foundation verified in Draft

- Independently reconcile reviewed head/merge and all five authoritative job logs against scoped results/export criteria
- Verify1035/no-skip application with18 actual SQL/four broker cases, controlled12 and browser/parser/docs; disclose one existing alias warning
- Preserve private current-authorized snapshots/downloads, safe formats and DAD/source-review correction history
- Gate offline EM-012 on this documentation checkpoint-own CI; retain Draft/unmerged and product/live limits

## EM-011 synthetic results/export candidate (historical snapshot)

- Add bounded retained contact/outcome/evidence reads and async private export snapshots with current tenant/source/role/data-revision/expiry fences
- Render standard-library formula-safe CSV/ZIP and literal-string XLSX with provenance; no new dependencies or live/production activation
- Add pure contracts/cursor/format tests and required real SQL/broker acceptance regressions; source review and actual CI remain pending

## 2026-10-13 — EM-010 scoped synthetic foundation verified in Draft

- Independently reconcile reviewed head/merge and all five actual job logs against authoritative progress/recovery acceptance
- Verify862/no-skip application including22 real SQL/four real-broker cases, controlled12 with durable browser completion and browser/parser/docs
- Preserve recovery/replay/cancel source corrections, driver/response-contract CI history and truthful unknown/partial outcomes
- Gate bounded offline EM-011 on this documentation checkpoint-own CI; retain Draft/unmerged and live/production limits


## 2026-10-13 — EM-010 offline execution/progress candidate

- Add forward-only current-lease extraction lifecycle, durable frontier/outbox/effects and auditable idempotent retry continuation
- Add truthful metadata counters, per-item outcomes and tenant/job-bound replay with fresh authorization before each frame
- Integrate actual controlled tooltip work with durable item completion; static browser-unavailable work remains explicit
- Add pure and actual SQL/broker/SSE regressions; source review and new-head CI pending, no live/production activation


## 2026-10-12 — EM-009 scoped synthetic foundation verified in Draft

- Independently reconcile exact reviewed head/merge and all five actual job logs against authoritative association/review acceptance
- Verify748/no-skip application including20 real PostgreSQL association cases, controlled12/browser/parser/docs; disclose existing alias warning
- Preserve current-version RLS and actual deletion-epoch corrections, tenant/batch scope and pending event-delivery limitations
- Gate bounded offline EM-010 on this documentation checkpoint-own CI; no merge/live/production activation

## 2026-10-12 — EM-009 offline association candidate

- Add deterministic evidence-backed HTML/PDF mapping, conservative IDNA normalization and separate role/identity/technical/outreach states
- Add tenant relational receipts, citation/affiliation relations and revisioned evidence-backed review with atomic history/audit/outbox
- Add forward-only migration 0006, identifier-only test API, contracts and pure/actual-PG regression cases; review/actual CI pending
- No live acquisition, SMTP/MX, export, UI or production activation

## 2026-10-12 — EM-008 synthetic/offline foundation verified in Draft

- Independently reconcile reviewed tree, five actual run/job logs and authoritative PDF acceptance criteria
- Verify 664/no-skip application and actual nine-PDF page/correspondence/refusal/resource/network/OOM checks; controlled 12/browser/docs pass
- Preserve conservative text-state refusal, unresolved identity and coarse-region/layout limitations, dependency notices and historical evidence
- Enable bounded offline EM-009 after this documentation checkpoint passes its own CI; no live/production activation

## 2026-10-12 — EM-008 bounded offline PDF candidate

- Add exact pypdf 6.20.1 without extras; retain BSD/Unicode glyph-data and distinct source notices in the effective inventory
- Add actual text-fragment/page-region, ordered role, footnote/two-column/line-wrap observations and explicit unsupported/partial outcomes
- Generate and visually inspect original synthetic standard-font PDFs; no third-party font program or publisher document
- Extend mandatory network-none parser assertions within unchanged security settings; review/actual CI pending, no acquisition/API/migration/live enablement

## 2026-10-12 — EM-007 synthetic/offline foundation verified in Draft

- Independently reconcile actual 599/no-skip application and eleven new runtime SQL cases against authoritative acceptance criteria
- Verify actual authored tooltip persistence/replay in controlled 12 plus browser, four-article network-none parser/OOM and docs on the reviewed tree
- Preserve failed-run history, warning caveats and separate association/validation/outreach states
- Enable bounded offline EM-008 after this documentation checkpoint passes its own CI; keep live/production/UI activation unavailable

## 2026-10-12 — EM-007 offline HTML/browser observation candidate

- Add bounded inert metadata, author/role/contact evidence and scoped follow-up observations; preserve separate identity/validation/outreach states
- Add forced-RLS idempotent test-only persistence with current source/purpose/retention fences and observed browser-upgrade guard
- Add actual authored tooltip/parser CI assertions within unchanged isolation; independent review/actual CI pending
- Correct disabled UI wording without exposing or fabricating product results

## 2026-10-12 — EM-006 synthetic/offline foundation verified in Draft

- Independently reconcile actual543/no-skip application including SQL/RabbitMQ discovery recovery and two-page network-none parser evidence
- Verify controlled12 and browser/docs on the reviewed exact tree; preserve initial failed-run history and warning caveats
- Enable bounded offline EM-007 only after this documentation checkpoint passes its own CI; retain live/production refusal

## 2026-10-12 — EM-006 offline discovery candidate

- Add explicit synthetic query/URL preflight, bounded two-page parsing and truthful dedup/cap/completeness state
- Add forced-RLS durable discovery checkpoints and identifier-only successor outbox with current tenant/source/deletion/revision fences
- Add test-only planning/status/page API and existing Celery discovery task; real SQL/broker/parser acceptance pending
- Preserve production/live/extraction refusal and unchanged container security settings


## 2026-10-12 — EM-004 synthetic/offline foundation verified in Draft

- Verify exact-head477/no-skip application and12/no-skip/no-warning controlled DNS/TCP/TLS/browser-policy cases plus actual browser/parser/docs CI
- Independently reconcile document16 criteria, strict owned topology cleanup and successful browser-selected-peer evidence; disclose one field-alias warning
- Enable bounded offline EM-006 after documentation checkpoint CI; preserve live-source/production refusal and unmerged Draft gates

## 2026-10-12 — EM-004f controlled protected transport candidate

- Wire shared hop plans into test-only actual A/AAAA snapshots, literal IPv4/IPv6 sockets and verified TLS
- Add closed disposable dual-stack CI topology and owned-pipe host current-tenant/browser mediation
- Add defensive protocol/topology/scope tests; actual isolation acceptance remains pending and full EM-004 partial

## 2026-10-12 — EM-004e shared per-hop planner verified as preparation in Draft PR

- Add unused network-free immutable scope/URL/public snapshot/selected-peer/deadline/redirect planning core
- Add pure scope, DNS/IP, peer, deadline, callback and redirect invariants; no actual acquisition/security acceptance claim
- Preserve all existing runtime, network, source, profile and workflow restrictions; full EM-004 remains partial

## 2026-10-12 — EM-004d synthetic DNS/pinning verified in Draft PR

- Add fixed test-only DNS-wire validation before immutable literal TLS dial, with shared deadline and current-policy recheck
- Add owned loopback DNS/TLS and tenant/browser mediation regressions; preserve all sandbox/profile/workflow controls
- Keep full EM-004 partial, production/live acquisition unavailable and EM-006 gated

## 2026-10-10 — EM-002 offline tenant foundation under review

- Add synthetic OIDC/session proof, server-authorized memberships/RBAC and organization lifecycle
- Add first Alembic/PostgreSQL migration with non-owner roles, forced RLS and real two-tenant/pool tests
- Add immutable disposable PostgreSQL CI image and updated exact dependency/license evidence
- Keep production provider activation, extraction and live/source/mail/AI integrations unavailable

## 2026-10-10 — EM-001 scaffold under review

- Add metadata-only FastAPI API and visibly unavailable React extraction UI
- Add isolated test-only fixture byte transport and real contract/configuration/API/component tests
- Pin compatible dependencies, commit locks and declared-license inventory with offline parity checks
- Add application CI and tested development commands; no migration, deployment or contact extraction


## 0.1.0 documentation baseline — 2026-10-08

Added the extraction-first product charter, BRD/PRD, multi-organization architecture, source and crawling specification, evidence-based identity model, proposed API/data contracts, durable job model, security/privacy controls, deployment/operations and commercial onboarding plan.

Added 18 core implementation tasks and five deferred extensions, requirement/test traceability, Codex instructions and first-task prompt, architecture decisions, synthetic web fixtures, and documentation/schema validation.

No application, live source connector, actual email collection, deployment, sending, AI integration or production benchmark is included. Repository visibility and project license remain unchanged/unselected respectively.

- EM-002 review correction: separate trusted authentication and tenant runtime database principals; defensive bootstrap-grant/inheritance checks and normal-login regression tests. Production activation remains unavailable.

- EM-003: synthetic source catalog/support matrix and tenant policy versions, owner/steward lifecycle, strict platform ceilings, current expiry/revocation/disable checks and real PostgreSQL/API regressions. Permission references remain opaque; synthetic credentials are null. No live execution introduced.

- EM-004a partial: bounded tenant-authorized in-memory fixture acquisition and URL/IP/pinning-contract tests. Live/browser execution remains unavailable; actual OS/socket/browser/parser isolation gate is unmet. No host security settings changed.

- EM-005 offline foundation: draft original-input requests, durable synthetic job/item/outbox/effect/usage records, tenant RLS, bounded reservations, generation/lease recovery and test-only Celery with pinned disposable RabbitMQ CI failure tests. Corrected independent review and exact-head 196-test actual PostgreSQL/broker CI passed; no source acquisition or production worker activation.

- EM-004b partial under review: actual test-only verified/pinned loopback TLS, inert bounded HTML observations and restrictive parser-only network-none/OOM CI diagnostics. Parser actual isolation evidence pending; browser profile/code absent, full EM-004 remains partial. No migration or production activation.

- EM004c synthetic browser boundary under review: owner-approved scoped container profile, pinned current default plus three namespace syscall names, locked dev-only Playwright and bounded credential-free fixture IPC. Actual browser/sandbox CI pending; full EM004 partial, EM006 gated, production/live extraction unchanged.

- EM-011 validation repair: bounded read-only settling for precisely owned IPv6 DAD before the unchanged strict controlled-transport gate; no settings or baseline changes.

## 2026-10-15 — EM-015a ScienceDirect adapter prerequisite candidate

- Add inert native V2 search plans, narrow DOI/PII normalization and bounded JSON-to-metadata parsing.
- Preserve ordered author metadata and row provenance; explicitly report search contact fields unavailable.
- Add DOI/PII deduplication and conservative pagination/conflict/resource-limit tests.
- Keep live execution, credentials, source grants, runtime registration and deployment disabled; full EM-015 remains partial. See [runbook46](docs/46-sciencedirect-adapter-prerequisite.md).

## EM-015b — bounded XML contact observations (candidate, 2026-10-15)

- Add an inert standard-library Elsevier-shaped journal-head XML parser with native XOCS identity binding and an explicitly unverified retrieval-wrapper compatibility profile.
- Preserve ordered first/corresponding authors, direct published email and affiliation evidence in a separate XML envelope using existing fact states; retain ambiguous/missing/unsupported outcomes.
- Add newly authored synthetic source-shaped fixtures and positive/adversarial XML, resource, identity and provenance tests. No live source, worker/tenant integration, new dependency, migration, credential, activation or isolated XML runtime claim. See [runbook47](docs/47-sciencedirect-xml-observations.md) and [validation](reports/em015b-validation.md).

## EM-015c — synthetic isolated XML pipeline (candidate, 2026-10-15)

- Add one explicit synthetic XML URL job and `fetch_xml` policy/media path without changing the original four-article search fixtures or existing tenant approvals.
- Feed a fixed bounded network-none container’s observations through current-authority retained persistence, conservative XML association evidence, human review and existing CSV/XLSX export.
- Add migration0012 preserving lifecycle/RLS/lease/admission guards, separate retained XML schema/examples, actual-container/database CI acceptance and hostile XML/resource checks under the inherited profile.
- No live source registration, real-wrapper certification, new dependency/credentials/grants/security setting, deployment or merge. [Runbook48](docs/48-synthetic-xml-pipeline.md) / [candidate evidence](reports/em015c-validation.md).

- Preserve original PR25 build/UI failures; admit only the authored XML fixture to the deny-all parser build context and couple static allowlist checks to every fixture COPY input. Corrected-head runtime gates remain required.
- Add opt-in synthetic UI worker readiness/task/claim/process counters and strict bounded cumulative-tail diagnostics; preserve original returns/exceptions and existing deadlines/readiness/queue/ACK/security behavior. No stall-fix or broker-acknowledgement claim.
- Correct diagnostic filtering to the pinned publisher’s exact empty AMQP exchange and add genuine publication/request/trace-signal regressions. Correct XML catalog parity and replay the original durable event while preserving forged-event denial; retain second-head failures and unresolved UI/alias-warning evidence.

## Synthetic solo-worker callback wake correction (candidate, 2026-10-15)

- Wake the original synthetic solo worker's pinned event loop when a ready-snapshot callback queues more work, using one coalesced nonblocking pipe byte and two owned close-on-exec descriptors.
- Preserve original callback/ACK execution, timeout/heartbeat/prefetch/pool settings, UI completion predicates, resource/security controls and diagnostic opt-in semantics; no dependency or migration.
- Add actual Worker/handler/strategy/registered-task/solo no-network regression and bounded reconnect/cleanup/error tests. Preserve PR26's six successful gates and failed actual UI, inherited Pydantic warning and unproven exact CI cause. Own-head actual service/UI/isolation validation remains required; [evidence](reports/worker-callback-wake-validation.md).

## EM-015g controlled normal-worker/operator candidate

Add a trusted Python-only executor factory to the normal claimed Celery path, retaining default provider refusal and identifier-only task bodies. Add separate normal operator keyboard→outbox→RabbitMQ→protected HTTPS→isolated XML→review→CSV/XLSX acceptance with explicit synthetic source-policy API preconditions and revocable sole-thread pipe ownership. Existing static UI8s, live-source refusal and isolation/resource controls remain unchanged. Candidate local/actual gate status: [validation](reports/em015g-validation.md).

## EM-017d — controlled curated XML consumption (candidate)

- Prepare and verify the existing synthetic XML package for fixed application and transport/operator CI gates, retaining unchanged runtime/profile/protocol and separate PDF/parser diagnostics.
- Bind actual parser-container evidence to the prepared immutable image and owner; retain strict alias collision/cleanup handling and all existing acceptance predicates.
- No live-source activation, production assembly, migration, registry publication, deployment or merge. See [runbook54](docs/54-curated-xml-integration.md) and [validation](reports/em017d-validation.md).

## EM-017e — observed packaged-base inventory (candidate)

- Add bounded read-only Debian/upstream-Python inventory and attribution hashes to existing metadata/XML probes, with strict host validation and canonical equality across builds.
- Preserve image/runtime/dependency/isolation and existing actual operator/packaging gates. No complete SBOM, vulnerability/license clearance, new scanner, deployment or source activation. [Runbook55](docs/55-packaged-base-inventory.md) / [validation](reports/em017e-validation.md).

## EM-017f owned test runtime composition candidate

- Add explicit test-only authenticated API composition with independent API, authentication and publisher SQL pools and owned failure/shutdown cleanup.
- Exercise it in existing controlled operator acceptance; preserve worker/source/isolation semantics and private SQL artifacts. Production assembly and live-source gates remain open.

## EM-017g owned test outbox publisher candidate

- Own one finite synthetic publisher connection/channel while reusing existing confirmed JSON task publication and durable outbox replay.
- Test partial publication, uncertain SQL marking, cleanup and caller-resource survival; consume the helper in the existing controlled operator journey.
- No migration, new service identity, supervisor, deployment or real-source activation. [Validation](reports/em017g-validation.md).

## 2026-10-20 — Private affiliation diagnostic candidate

- Reproduce conservative affiliation selection with authored synthetic counterfactuals.
- Add an explicit private fixed-counter diagnostic candidate, separate from normal
  observations and one-shot acquisition; see the design and validation report.
- Real-sample cause remains unproven; no association rule is relaxed.

## 2026-10-20 — One-sample fixed-counter diagnostic candidate

- Add a separately scoped initial-event composer for the same immutable article,
  with diagnostic-purpose rights, exact PR44 controls and redacted cleanup gating.
- Preserve original acquisition controls and reviewed diagnostic/parser source.
- Track synthetic validation and the single authorized actual attempt in the
  [report](reports/one-sample-affiliation-diagnostic-validation.md).

## EM-017 durable service reference runtime candidate

- Add exact tenant/resource/purpose service authority with independent worker and
  publisher SQL logins, immutable bounded lifetime and explicit revocation checks.
- Package API/web, worker and finite publisher entrypoints for the closed authored
  HTML reference profile; preserve human sessions and isolated XML controls.
- Add forward-only migration 0014 without historical grants or actual logins;
  refuse legacy restore of unsupported service authority state.
- Track remaining actual runtime/operator/CI acceptance in [document 66](docs/66-durable-service-reference-runtime.md).

## Pending — installed controlled XML reference integration

- Add an explicit synthetic XML service profile, normal installed capability and
  preflight display, and narrow supervisor-owned provider/parser transport.
- Preserve default authored HTML, separate XML policy approval, XML v1 warnings,
  review/export permissions and all legacy private one-file controls.
- Require confined installed worker, immutable parser identity, owned cleanup and
  verified local Docker-control exposure. Actual acceptance remains pending.

- Add forward-only migration 0015 for private delegation executable-plan reuse,
  preserving fresh authority predicates and exact schema readiness. Actual SQL
  warm-cache revocation and installed XML performance acceptance remain required.
- Keep minimal rejected service configuration validation independent of worker
  execution imports, with the existing configuration class re-export preserved.

- Implement an opt-in durable journey for nine digest-pinned authored PDF fixtures, retained evidence/review/export, bounded isolated protocol and forward migration 0018. Default/external PDF acquisition stays disabled. Local SQL proof is separate from blocked actual container acceptance; unpublished candidate remains incomplete.

- Use the parser-only temporary Docker client configuration for authored PDF execution, preserving the verified local endpoint, environment guard and all isolation limits. Standard image build/installed acceptance remains incomplete.

- Compose the controlled worker PDF byte-parser with the supervisor-selected immutable parser image, retaining fixture identity/digest checks and all SQL fences. Add actual RPC/SQL proof and failure-only controller timing diagnostics; installed/broker/CI acceptance remains pending.

- Recognize the nine registered authored PDF routes in the composed fixture service binding; preserve default HTML refusal and normal SQL authorization. Add route/refusal and atomic rollback regressions.

## Unpublished retained paper identity candidate

- Add conservative tenant-local observed-DOI selection across retained jobs,
  preserving separate evidence, authors and reviews; no live acquisition.
- Forward-only migration 0019 adds a derived identity index and filtered export
  checks. Validation is in progress; no deployment or public release is claimed.

## Unpublished source-filter contract candidate

- Record explicit journal and article-type requests and refuse unsupported or
  explicitly empty journal filters rather than broaden a search.
- Exercise synthetic source-side filters and describe documented provider-native
  ScienceDirect search terms offline; no source activation or entitlement is implied.
- Add a transient, separately audited review-context view with current checks on
  both source batches. It neither attaches evidence nor changes review/export state.
