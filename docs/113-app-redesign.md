# 113 — Clearer app: menu, Home and wording

**Status:** Part 1 in review, 2026-12-22. Work package WP-3.2, part 7 (screens only).

The owner found the app confusing and asked what the flow is. A mockup was agreed first, with navy kept as the main colour and deep orange or amber as the second one.

## Part 1

- **Menu.** Six entries instead of thirteen, in the order people work: Home, Find authors, Contacts, Email, Replies, Settings. Related pages are tabs inside an entry. `apps/web/src/navigation.tsx` holds the entries and every page's title and one-line description. The screen ids used inside the code did not change.
- **Home.** What is waiting for you (replies, contacts to check, campaigns to approve), the four steps of the work, and recent searches. If a count cannot be read, Home says so. It never shows a failed check as "nothing waiting".
- **Colours.** White and grey for reading, navy for the frame, deep orange for the main button and the active tab, amber only on navy. This is the 70-20-10 rule.
- **Wording.** The menu, page titles, Home and the safety notices are in plain words.

## What people still see

- The demo notice and the name of the active organization are on every screen.
- The limits of this version are on New search, under "Where we can search" and on Home.
- Approving a source does not turn on live reading, and this is still said next to the approval.
- The organization's ID moved from every page heading to Settings, as "Support reference".

No API, permission, database or sending rule changed.

## Screen tests

The isolated browser tests open pages with `open_screen`, which uses the keyboard on the menu entry and then on the tab. Some backend tests freeze the steps of those browser tests by hash. The hashes did not change: `services/backend/tests/menu_steps.py` turns each `open_screen` call back into the old button press, and the new empty-Home sentence back into the old one, before hashing, so any other change to a step still fails. One test checks that the page list in the browser tests matches `navigation.tsx`.

## Not done yet

- The inside of each page (Find authors, Contacts, Downloads, Email, Replies, Settings) still has the old technical wording.
- Lists of searches show an ID, not the topic.
