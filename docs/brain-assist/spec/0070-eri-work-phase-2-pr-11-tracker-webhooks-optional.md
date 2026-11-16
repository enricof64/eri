## 70. ERI Work, Phase 2 PR 11: tracker webhooks, optional (2026-10-15, branch `feat/work-p2-sync-webhooks`)

[Design](../../design/work-phase2.md) §6.3, §12 PR 11. Deploy guide: [`docs/deploy/tracker-webhooks.md`](../../deploy/tracker-webhooks.md).
Modules: `brain-assist/assist/tickets/sync/hooks.py`, `…/sync/routes.py`, `…/providers/github.py`,
`mem0-api/ticket_sync.py` (deliveries). No migration (`brain_sync_deliveries` is 0010's).

### 70.1 Switches

Off unless `TICKETS_SYNC_ENABLED=1`, `TICKETS_WEBHOOKS_ENABLED=1` and `TICKETS_WEBHOOK_BASE_URL` (https only) are all set
(`brain-assist.env`). Off → the public path answers `404`, setup `409 tracker.webhooks_disabled`. Hooks are kept in
`ticket_hooks.sqlite` next to the history (`TICKET_HOOKS_STORE`). **No secret in the environment**: each tracker's hook
has its own random 256-bit secret, created at setup, encrypted with `MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE`; recreating
the hook rotates it.

**A listener of its own**: the hook path is NOT on brain-assist's API port. While webhooks are on, the process also serves
`hooks_app` — that one route and nothing else (no docs, no health; 404 elsewhere) — on `TICKETS_WEBHOOK_PORT` (8001 in the
container), published by compose as `SB_HOOKS_PUBLISH` (default `127.0.0.1:8791`; set the LAN address the public proxy
uses). The public proxy points there, never at 8790.

### 70.2 The public path

`POST /hooks/github/{hook_id}` (no login; `hook_id` 16–64 URL-safe chars): unknown → `404`; > 1 MiB → `413`;
`X-Hub-Signature-256` ≠ HMAC-SHA256 of the raw body under the hook's secret (`compare_digest`) → `401`; > 120/min per hook →
`429`; events other than `issues`, `issue_comment`, `label`, `pull_request`, `ping` → `204`; a delivery id already seen
(`POST /v1/internal/tickets/sync/deliveries`, service only, pruned after 7 days; checked only after the signature) → `204`;
a repository other than the tracker's → `204`. Otherwise the tracker is due at once (`engine.hint` + worker kick) —
**the payload is a trigger only**, nothing in it is written. While deliveries arrive (last within 2 h) the tracker's
polling becomes a reconcile every 30 min.

### 70.3 Setup (owners/admins of the space)

`GET|POST|DELETE /v1/app/spaces/{sid}/projects/{pid}/tracker/webhook[?ref=]` and `POST …/webhook/test`. Creating replaces
the tracker's previous hook (removed from GitHub, best effort) and installs the new one through the API
(`POST /repos/{o}/{r}/hooks`, JSON, the four events) when the token may; otherwise the answer carries `manual: true`, the
URL and **the secret, once**. Status never shows the secret: `configured`, `url`, `installed`, `deliveries`,
`last_delivery`, `last_event`. Delete removes it from GitHub too when possible (`removed_from_tracker`). The self-test signs
a `ping` and sends it to the public URL from the server: `reachable` + `status`, and a `hint` for 302 (login proxy),
401, 403 (firewall), 404.

### 70.4 Deviation from the design (for owner review)

Design §6.3 suggested oauth2-proxy `--skip-auth-route` for the hook path. With `--reverse-proxy` on, a skip-auth rule is the
precondition of GHSA-7x63-xv5r-3p2x (`docs/deploy/oidc.md` §5.4, and the compose file says not to add one). The deploy
guide instead uses a **separate public proxy** for a dedicated hostname (the owner's design: its own public Caddy with
CrowdSec, only `POST /hooks/github/*` from GitHub's hook ranges, 404 for everything else, never chained to the private
proxy) pointing at the webhook-only listener. `scripts/github-hook-ranges.py` keeps GitHub's ranges (`hooks` of
`api.github.com/meta`) as a Caddy matcher, rewritten only on change (exit 10 → reload), the old list kept on errors.

### 70.5 Tests

`brain-assist/tests/test_ticket_hooks.py`: off without the switches (also with a non-https base URL); installed vs manual
setup, secret once and encrypted at rest, owners/admins only; a valid delivery triggers and is counted, a replay does
nothing, bad/missing signatures, unknown or malformed hook ids and oversized bodies are refused before anything is
recorded; other repositories and events do not trigger; rate limit; polling becomes a reconcile; self-test and its hint;
delete removes the GitHub hook; the listener serves the hook and nothing else, the API port does not serve it, it starts
only when on. `tests/test_github_hook_ranges.py`: only the `hooks` key, sorted, bad answers refused, file replaced only on
change and kept on errors.

