# 103 — Jev over the egress proxy: transport, limits and how to switch it on (WP-5.2b)

**Status:** Built and tested against mocks on 2026-12-09. **The owner approved the external data flow on 2026-12-12** (document 93 section 10). The deployment wiring is built (steps 2 and 5 below). It is still off in every deployment until the operator adds the OpenRouter key and provisions with `--decision-provider`. Each tenant must then switch the provider on and acknowledge the notice in its own decision settings (WP-5.2; background in [document 18](18-future-outreach-and-ai.md)).

## What was added

| Piece | Where | What it does |
|---|---|---|
| `EgressProxyTransport.post_json` | `fetching/egress.py` | One HTTPS POST through the egress proxy on a tunnel of its own, closed afterwards. Sends only fixed headers plus `Authorization: Bearer …`. Body is capped at 64 KiB and reply at 1 MiB. No redirects, JSON replies only. The key is checked for shape and never logged. This is the transport's only request with a body or a credential. |
| `jev_post` | `monitor/jev_transport.py` | Turns HTTP statuses into short codes: `auth_failed`, `payment_required`, `rate_limited`, `provider_unavailable` and so on. Retries once, only on a server error or a broken connection, waiting at most 8 s. Never retries a 4xx, including 429. The reply must be one JSON object of at most 256 KiB. |
| Daily cost cap | `monitor/decision_routes.py` | Before each external call, the tenant's spend on decisions since 00:00 UTC is summed from `reply_decisions.cost`. At or over the cap, no call is made: the reply is recorded as `provider_error / cost_cap_reached` and goes to the attention queue. Each tenant has its own spend. |
| `jev_from_environment` | `monitor/jev_transport.py` | Off unless `EM_JEV_ENABLED` is exactly `true`. Reads the key from a secret file, and fails at start-up if the switch is on but the key is missing. |

## Limits respected

* **Provider rate limits.** A 429 is never retried within a run. The message stays a provider error, `decide-pending` picks it up on a later run, and a person sees it in the queue in the meantime.
* **Cost.** The cap defaults to 1.00 per tenant per UTC day in the provider's currency, set by `EM_JEV_DAILY_COST_CAP` (above 0, at most 100). The real cost per reply is not measured yet: check it on the first approved run and set the cap from that figure.
* **Data sent.** Only the minimised subject and text (WP-5.2 `minimise`: quoted history, signatures and addresses removed, at most 4,000 characters). A test checks that addresses and quoted text are not in the request body.

## Switching it on (owner steps, after approval)

1. **Done (2026-12-12):** the owner approved the data flow (D3 in document 93).
2. **Done (2026-12-12):** `openrouter.ai` is on the egress allowlist through the new generator input `approved-services.json` (service `decision-provider-jev`, whose host comes from `JEV_HOST` in the code, not from the file). Run the egress acceptance check on the next installed run.
3. **Owner:** put the OpenRouter key in `<secrets folder>/openrouter_api_key`, mode 0600. Never put it in an environment variable or in Git. Claude never handles it.
4. **Operator:** run `provision api --decision-provider [--decision-cost-cap <amount>]` (document 95, step 6). It refuses `decision_key_missing` without the key file, and it names `decision_provider_key` and the cap (default 1.00 per tenant per UTC day, above 0 and at most 100) in `api.json`. Start with `-f compose.decision-provider.yaml`, which mounts the key into the API.
5. **Done (2026-12-12):** `production_api.decision_parts` builds the Jev provider from the key file over the egress proxy (only `openrouter.ai`) and sets `Foundation.decision_providers` and the daily cap. Without the key file, no tenant sees the provider as available. `EM_JEV_ENABLED` (`jev_from_environment`) remains for the development server only.
6. **Each tenant:** an owner or admin turns the provider on under decision settings (Inbox screen) and acknowledges the notice.

## Tests

`services/backend/tests/test_jev_transport.py` (31 tests). The mock transport covers the request shape, the status codes, retry rules, transport failures, invalid replies, refusals, the key never being shown, and the off-by-default switch. The fake egress proxy covers the POST's headers and the refusals before connecting. A two-tenant test shows the cap sending replies to a person without a call, and each tenant's spend counted separately.
