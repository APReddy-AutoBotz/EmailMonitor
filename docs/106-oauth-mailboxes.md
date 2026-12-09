# 106 — OAuth sign-in for Microsoft 365 and Gmail mailboxes (WP-4.1 part 2)

**Status:** Built and tested against in-process mock providers on 2026-12-09. **No deployment can reach Microsoft or Google yet.** `Foundation.oauth_http` and `oauth_redirect_uri` are unset everywhere, so the routes answer 503. Connecting needs the owner's approval of the provider hosts, an OAuth app registered by the owner, and a manual check against the owner's own test mailboxes (document 94, WP-4.1 exit criteria).

## What was added

| Piece | Where | What it does |
|---|---|---|
| Provider specs | `reach/oauth.py` `SPECS` | Fixed endpoints and scopes. Microsoft Graph: `offline_access`, `Mail.Send` and `Mail.Read`, with the tenant's directory or `organizations`. Gmail: `gmail.send` and `gmail.readonly`, with offline access and consent. |
| OAuth app per tenant | `GET/POST /organizations/{id}/oauth-clients` | Owner or admin only. The client ID is kept as text. The client secret is sealed with the tenant's key and never returned, and a validation error cannot echo it. Each change is a new revision, checked against the expected one. |
| Sign-in start | `POST /organizations/{id}/mailboxes/{mailbox}/oauth/start` | Returns the provider's authorize URL with a one-time `state` (`<organization>.<random>`), stored only as a SHA-256 hash, and a PKCE S256 challenge. The verifier is stored sealed. The state is valid for 10 minutes. |
| Callback | `GET /api/v1/oauth/callback` | Uses the state once, before any provider call. The state must belong to the member who started the sign-in, in the same tenant and unexpired. The code is exchanged with the verifier, and the scopes and refresh token are required. The account's own address is read from the provider (Gmail `users/me/profile`, Graph `/me`) and must be the mailbox address, or nothing is stored. The refresh token is sealed into `mailbox_secrets`. |
| Setup check | `POST /mailboxes/{id}/check` | For OAuth mailboxes it refreshes the token and confirms the account again. `ok` makes the mailbox ready; otherwise it records a short code such as `invalid_grant` or `account_mismatch`. |
| Sending | `oauth.send_message` | Graph `POST /me/sendMail` with the MIME message base64-encoded as `text/plain` (expects 202). Gmail `POST users/me/messages/send` with `{"raw": base64url}` (expects 200). Statuses become short codes such as `rate_limited` and `auth_failed`. |
| Migration 0050 | `oauth_clients`, `oauth_states` | Row-level security limited to owner and admin. Rows can't be deleted. A state can only change from unused to used, by its creator, before it expires. |

## Safety properties (tested)

* Only the fixed provider hosts, over HTTPS on the default port, can be called. Any other URL is refused before the transport sees it (`host_not_allowed`).
* Provider replies are data. Only typed fields are read, replies are capped at 64 KiB, and error text such as `error_description` is never relayed: a refusal is a short code.
* Client secrets, codes, access and refresh tokens never appear in an API response, and the stored ciphertexts don't contain them in plain text.
* Replay, forged state, another member's state, another tenant's member, refused consent, the wrong account and an expired state all store nothing.
* A password cannot be stored for an OAuth mailbox, and an OAuth mailbox cannot be checked with a password.

## Not built yet (partial)

1. **Real transport.** `OAuthHTTP` needs an implementation over the egress proxy. Its form-encoded token POST and its GET/POST calls with a bearer token are not covered by `post_json`. The allowlist generator also needs the six provider hosts as an approved input (as with Jev in document 103).
2. **Sender wiring.** Campaigns, digests and acknowledgements take one deployment `Sender(mailbox_id, message)`. A dispatcher that opens the mailbox's sealed refresh token, refreshes it (keeping a rotated refresh token), and then calls `send_message` or SMTP by connector is the Go-Live step. It is deliberately not wired.
3. **Reading mail.** Graph delta and Gmail history ingestion (WP-5.1 connectors) are not built. Inbox reading still uses the injected `MailSource`.
4. **Browser return.** The callback answers JSON. The web UI page that starts the sign-in and shows the result, and a check that the session cookie is sent on the provider's top-level redirect (SameSite=Lax or stricter), come with the UI work.
5. **Google verification.** `gmail.readonly` is a restricted scope. Publishing a Google app for other organisations needs Google's verification (D5, document 101). An internal app or each publisher's own app avoids it.

## Owner steps (later)

1. Approve the provider hosts: `login.microsoftonline.com`, `graph.microsoft.com`, `accounts.google.com`, `oauth2.googleapis.com` and `gmail.googleapis.com`.
2. Register an OAuth app in Microsoft Entra and/or Google Cloud with the redirect URI `<public origin>/api/v1/oauth/callback`. Enter its client ID and secret under the tenant's OAuth apps. Claude never handles the secret.
3. Sign in with the owner's own test mailbox for each connector and run the setup check (the manual exit check of WP-4.1).

## Tests

`services/backend/tests/test_oauth_mailboxes_tenant.py` has 6 tests:

- the authorize URL, PKCE and the state format;
- token exchange refusals, including no provider text, missing scope, wrong client, an oversized reply and no refresh token;
- host pinning;
- the send shapes for both providers;
- a full two-tenant sign-in for Gmail and Graph, with every refusal path, the setup check, refresh failure, the password route refused, no secrets in responses, and the database guards;
- an expired state refused before any provider call.
