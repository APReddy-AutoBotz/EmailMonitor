# 109 — The Manager role: design and decisions

**Status:** Approved by the owner on 2026-12-11 as recommended (R1 option A, R2 no, R3 no). Built in migration `0057_manager_role`.

## Why

Document 93 names a Manager several times. A Manager approves campaigns before they are sent (NR-R06), reads the dashboard per journal and mailbox (NR-M10) and receives the digest (NR-M11). Until now, owners and admins have acted as Managers. That forces a customer who wants someone to approve campaigns to make that person an admin, who can also manage members, mailboxes and their passwords.

## What a Manager can do (recommended)

| Action | Owner | Admin | **Manager** | Operator | Viewer |
|---|---|---|---|---|---|
| Read the organization, results, dashboard, inbox and queue | yes | yes | **yes** | yes | yes |
| Approve a campaign (NR-R06) | yes | yes | **yes** | no | no |
| Set up, preview and send the manager digest (NR-M11) | yes | yes | **yes** | no | no |
| Read the monthly usage statement | yes | yes | **yes** | no | no |
| Work replies in the attention queue | yes | yes | no (reads only) | yes | no |
| Prepare and dispatch campaigns, write templates | yes | yes | no | yes | no |
| Manage mailboxes and their passwords, members, decision provider, schedules, publisher hosts | owner/admin only | | no | no | no |
| Export results | owner, admin, data steward | | no | no | no |

A Manager can't change who is a member, connect or read a mailbox's password, switch the decision provider on, or export contacts. The scheduler's own role (document 107) is unchanged.

## Decisions for the owner

| # | Question | Recommendation |
|---|---|---|
| R1 | Add Manager as its own role with the rights above? (A) Yes, as above. (B) Yes, but approving campaigns only. (C) No, owners and admins stay the managers. | **A.** It matches document 93: the person who approves campaigns also reads the results and gets the digest, but can't touch mailboxes or members. |
| R2 | Should a campaign need a second person to approve it (the person who prepared it may not approve it)? | **Not now.** A one-person customer would be unable to send. This can be a per-tenant setting later. |
| R3 | Should a Manager also export results? | **No.** Exports hold contact addresses. Owner, admin and data steward keep that right. |

## What changes (with option A)

* Migration `0057_manager_role`: the memberships check allows `manager`. The campaign guard lets a manager move a draft campaign to approved and nothing else: any other change in the same update, any other campaign write, a suppression or a seed address is refused. The digest guard, the digest schedule (kind `digest` only) and the usage statement accept `manager` next to owner and admin.
* `organizations/roles.py`: `Role.MANAGER` with `campaign.approve`, `digest.manage` and `billing.read` only, on top of reading.
* The web app's member screen offers Manager, and the session accepts the role.
* Tests: `tests/test_manager_role_tenant.py`, two tenants. An owner adds a manager through the members route. The manager reads campaigns, the dashboard and the queue. The manager can't create a campaign, a journal, a mailbox secret or a member, dispatch or pause. The manager approves, and `approved_by` names them. The manager saves the digest settings, which creates the digest schedule, and reads the usage statement. Tenant B's manager gets 404 on all of A's routes. Using the manager's own session, the database refuses renaming a campaign, adding a suppression and creating an inbox-check schedule. The capability table is pinned.
