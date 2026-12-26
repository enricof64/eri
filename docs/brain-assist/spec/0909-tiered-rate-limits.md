## 909. Tiered rate limits (2026-12-13, branch `feat/ratelimit-tiers`)

brain-assist had several one-off limits (invalid tokens, WebSocket counts, GIF search, mail, text tools),
each with its own number and none for an authenticated person in general. This section adds one small
module, `assist/ratelimit.py`, with a public table of budgets (tiers). The older limits are unchanged.

### 909.1 Contract

| Tier | Counted per | Default | Applies to |
|---|---|---|---|
| `user` | verified person (`principal.user_id`) | 600 per minute | every HTTP route that depends on `require_principal` |
| `expensive` | verified person | 30 per minute | not wired to a route yet: routes that cost money or a model call `ratelimit.check("expensive", user_id)` |
| `voice` | verified person | 60 per minute | each `text` and `audio_end` on the assistant's WebSocket and each dictation socket: those sockets authenticate without `require_principal`, so the `user` tier never saw them |
| `ip` | client address (`clientip.client_ip`) | off | all HTTP except `/health*`, before authentication; opt-in |

- Fixed window of 60 s, in memory, one process. A restart resets the counters. At most 4096 keys are kept, oldest first, so a flood of distinct keys cannot grow memory.
- Over the budget: `429` with `{"error": {"code": "rate.limited", ...}}` and a `Retry-After` header (whole seconds, at least 1). Refused requests are not counted, so the wait never grows.
- `ASSIST_RATE_USER`, `ASSIST_RATE_EXPENSIVE`, `ASSIST_RATE_VOICE`, `ASSIST_RATE_IP`: budget per minute; `0` turns the tier off; an invalid value falls back to the default.
- The `user` tier is checked inside `require_principal`, after the token or the proxy identity is verified. A request without a valid identity never reaches it (it is answered `401` first; invalid-token floods stay with `ASSIST_AUTH_FAIL_LIMIT`).
- `ip` is off by default on purpose: behind a reverse proxy every request has the proxy's address unless `ASSIST_TRUSTED_PROXIES` is set, and then one address is one bucket for everybody. Turn it on only with that variable set.

Not done, on purpose: WebSocket frames (their own caps, `ws.py`), multi-replica sharing (brain-assist runs one process; a shared store would be needed first), per-route budgets (a tier is a bucket, not a route), changing the existing per-feature limits.

### 909.2 Tests and what is verified

`brain-assist/tests/test_ratelimit.py`: budget and `Retry-After`, independent keys and tiers, refused requests not extending the window, off switch and bad values, bounded memory, the user tier counted per verified person (and never for unauthenticated requests), the opt-in `ip` tier and `/health` exempt. The suite resets counters between tests (autouse fixture in `conftest.py`).
