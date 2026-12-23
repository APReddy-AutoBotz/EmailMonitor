# 114 — Clearer app: menu, Home and wording

**Status:** Part 1 merged in #188, part 2 merged in #190, part 3 merged in #193, part 4 merged in #194, part 5 merged in #195, 2026-12-22. Work package WP-3.2, parts 7 to 11 (screens, and one field in the list of searches).

The owner found the app confusing and asked what the flow is. A mockup was agreed first, with navy kept as the main colour and deep orange or amber as the second one.

## Part 1

- **Menu.** Six entries instead of thirteen, in the order people work: Home, Find authors, Contacts, Email, Replies, Settings. Related pages are tabs inside an entry. `apps/web/src/navigation.tsx` holds the entries and every page's title and one-line description. The screen ids used inside the code did not change.
- **Home.** What is waiting for you (replies, contacts to check, campaigns to approve), the four steps of the work, and recent searches. If a count cannot be read, Home says so. It never shows a failed check as "nothing waiting".
- **Colours.** White and grey for reading, navy for the frame, deep orange for the main button and the active tab, amber only on navy. This is the 70-20-10 rule.
- **Wording.** The menu, page titles, Home and the safety notices are in plain words.

## Part 2

- **Searches by topic.** The list of searches and the page of one search show the topic or the link. The ID is small text on the search's own page, and each "Open" button still names it for screen readers. `GET /jobs` returns a new field `topic`; it needs the same permission as before, and the full request was already readable per search.
- **Find authors.** New search, Searches, the page of one search and saved searches are in plain words.
- **Contacts.** All contacts, To check, the proof dialog and Downloads are in plain words. Limits stay on the screen, for example that a mailbox was not tested and that finding an address does not mean you may email it.
- **Loading.** The goal and time panels say that they are loading. Before, they said the data could not be read.

## Part 3

- **Email.** Two steps in order: write a message, then send it to contacts. Both lists load at once and the forms open from a button. A preview is made by choosing a confirmed contact instead of typing two IDs. A new campaign chooses a search by its topic instead of a typed job ID, and choices stay while you page through its contacts. No address can be typed for a campaign, as before.
- **Replies.** Replies to answer come first and load at once, and each one can be read there. Then come all messages (the last 7 days at once), the numbers, the summary email for managers and how replies are sorted.
- **Limits that stay on the screen.** An owner or admin approves a campaign before anything is sent; only your own test addresses get email until go-live; "Send one message" sends one message and the rest are not sent by themselves; the app never follows what a message says and does not answer anyone.
- **Demo.** The demo server returns made-up messages, campaigns and replies, so these pages can be looked at. It cannot send or save.

## Part 4

- **Settings.** Organization and mailboxes, Where we can search, Usage and Activity log are in plain words. The limits sit in a grid. The full source rules moved behind "All rules (technical)"; the text that someone approves still names the version, the allowed steps and how long data is kept.
- **Where we can search.** Two fields that could never be filled in were removed.
- **Deleting a search and do not contact.** Both say what happens at once and what cannot be undone. Deleting still says that all files made so far in the organization stop working, and that the data is erased from the server and its backups later, in separate steps.

## What people still see

- The demo notice and the name of the active organization are on every screen.
- The limits of this version are on New search, under "Where we can search" and on Home.
- Approving a source does not turn on live reading, and this is still said next to the approval.
- The organization's ID moved from every page heading to Settings, as "Support reference".

## Part 5

- **Open access articles.** Plain words, and it says first that the articles are made-up samples. Results no longer run out of the page to the right. The label that said "needs review" next to every linked address is gone, because it was the same on every row; "Can it be downloaded?" shows what a person needs to know.
- **Check the proof.** The lower panels (earlier decisions, about the article, how well it was read, compare with another article) and the technical lines use plain words. They still say what is not known: a missing institute is not proof that there is none, an earlier decision may no longer apply, and another article does not prove that it is the same person.
- **Status words and activity names.** `apps/web/src/words.ts` gives the plain words. A name it does not know is shown as the server sent it.

No permission, database table or sending rule changed. The only API change is the `topic` field in part 2.

## Screen tests

The isolated browser tests open pages with `open_screen`, which uses the keyboard on the menu entry and then on the tab, unless the menu entry already opened the right page. Some backend tests freeze the steps of those browser tests by hash. The hashes did not change: `services/backend/tests/menu_steps.py` turns each `open_screen` call back into the old button press, and the new wording in its table back into the old wording, before hashing, so any other change to a step still fails. One test checks that the page list in the browser tests matches `navigation.tsx`.

## Not done yet

- Reasons that come from the server, such as "source policy changed", still show the server's words.
