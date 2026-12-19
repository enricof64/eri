# Narrowing the all-scope service token, in stages

Status: stage 1 implemented (this change); stages 2-5 are a plan.
Origin: audit of 2026-12-19, finding 1.1 ("the service token makes brain-assist a deputy for every person").

## 1. The map (read from the code, not from the docs)

### Where the token is born

- `BRAIN_REST_TOKEN` is a value in `.env`. `install.sh` generates it; `install/harden.sh auth` may replace it with
  an `sbmcp_` token minted through `POST /v1/mcp-tokens/`.
- At start-up eri-brain-api registers it as the `mcp_tokens` row `internal-services`, scope `all`, no expiry, only
  the SHA-256 stored (`brain_api/tokens.py` `register_service_token`; only in `REST_AUTH_MODE=enforce`).
- Two paths turn it into an `Actor` (`packages/brain_core/auth/actor.py`):
  - a bare hex value equal to `BRAIN_REST_TOKEN` -> `_from_service_token`: scopes `[all]`, `service=True`, not admin;
  - an `sbmcp_` value (after `harden`) -> `_from_mcp_token`: scope `all`; `service=True` only when the row name is in
    `BRAIN_SERVICE_TOKEN_NAMES` (default `internal-services`).
- The front door is `shared/rest_auth.py` (both eri-brain-api and eri-rag-api): it accepts any registered, unexpired
  row and caches the verdict 60 s.

### Who holds it (same value everywhere)

| Holder | How it uses it |
|---|---|
| brain-assist (`assist/brain.py` `_req`, `auth.py`, `auth_providers.py`, `notes_internal.py`, `notes_backend.py`) | every data call; the person is a `user_id` parameter |
| dashboard nginx (`eri-brain-dashboard/nginx.conf` 4 injecting locations) | `Authorization: Bearer ${BRAIN_REST_TOKEN}` plus `X-Forwarded-Email`, `X-Brain-Origin` |
| eri-mcp, eri-brain-ingest, vdirsyncer (contacts compose), eri-core(-mcp) | each its own container env, same value |
| eri-brain-api itself (`brain_api/config.py` `_REST_H`) | calls towards eri-rag-api |

### What the core already does about it

- Precedence is identity > admin token > MCP token > service token (`ActorResolver.resolve_headers`). A request
  carrying a vouched `X-Forwarded-Email` (+ `X-Brain-Proxy-Secret`) becomes THAT person, even if the bearer is the
  service token. This works only with `BRAIN_TRUST_IDENTITY_HEADER=1`; the compose default is `0`, so in a default
  install the identity header is ignored and nginx's token is all-scope (the LAN port is narrowed to the primary
  person by `apply_origin`, `BRAIN_LAN_NARROW`).
- `Actor.can_write` returns True for any unrestricted actor before it looks at `write_scopes`, and `_from_mcp_token`
  drops `writable_scopes` for scope `all`: **a read-only all-scope credential cannot be expressed in the Actor**. It
  can be enforced at the front door, which is what stage 1 does.
- `capabilities` on tokens is not a usable read marker: unbound tokens may only carry `code.capture`, and an
  unmapped route is refused (fail closed).
- Work spaces narrow the service token with the `X-Brain-Space` header (`assist/spaces.py` `header_for`).
- Routes under `/v1/internal/*` need `require_service`: a service credential by name. They return connector
  credentials in clear.

### Which brain-assist calls really need scope `all`

Everything in `assist/brain.py` (44 `_req` calls) names its user in `params`/`json`; none of them needs a
cross-person view *for the sake of the call*. What needs more than "one person" is:

- cross-person reads that are a feature: `family` / shared scopes and agent scopes (a person's `expand_scopes`
  already includes them), and the cron jobs that act for everybody (birthdays, briefings, retention);
- the calls under `/v1/internal/*` (groups members, integrations, spaces, projects) and `/v1/users/by-email`: they
  are service-to-service by design and must keep a service credential;
- ingest and the memory-chain scripts, which write for every owner.

So the truly "needs all" set is small and mostly background. The per-request, user-driven calls (chat turn, tools,
voice, history) are the ones that could be narrowed to the person. Not verified call by call: rag-api's own use of
the identity (it has an `ActorResolver` subclass, but line 312 of `eri-rag-api/server.py` checks the scope string
for non-MCP actors); check it before stage 3.

## 2. What each stage does and does not buy

The honest line: a read/write split protects **integrity** if a credential leaks. It does **not** close finding 1.1
(a brain-assist bug that reads another person's data). Only stage 3 does, and only if the person is derived from the
authenticated principal, never from the call's own `user_id` argument (a wrong `user_id` would just produce a
matching header).

## 3. The stages

### Stage 1 - read-only service token (implemented)

- New optional `BRAIN_REST_TOKEN_RO` (an `sbmcp_` value, different from `BRAIN_REST_TOKEN`).
- eri-brain-api registers it as `internal-services-ro` (scope `all`, no expiry). It is not in
  `BRAIN_SERVICE_TOKEN_NAMES`, so `/v1/internal/*` stays closed to it.
- `shared/rest_auth.py` refuses any write made with it (403, `X-Error-Code: token.read_only`) on both REST services,
  in every mode but `off`, before any route runs. Allowed: GET/HEAD/OPTIONS and the POST routes that only search
  (`/v1/memories/search`, `/v1/ask`, `/v1/search`, `/v1/documents/query`; exact paths).
- brain-assist (`assist/brain.py` `_h_for`) uses it for reads and those searches, never for `/v1/internal/*`; a read
  answered `auth.service_only` is retried once with the full token.
- Default unchanged: with `BRAIN_REST_TOKEN_RO` unset nothing is registered and the headers are byte-identical.
- Bonus: `mcp_tokens.last_used_at` of `internal-services-ro` shows how much of brain-assist traffic is read-only.

Acceptance: core tests (write -> 403, read and search -> 200, unset -> no effect, log mode too);
`test_secure_defaults` registration cases; brain-assist header-selection tests. Production: set the variable,
recreate eri-brain-api, eri-rag-api and brain-assist; check `last_used_at` moves and no `token.read_only` 403 in the
logs of a normal day.
Rollback: unset `BRAIN_REST_TOKEN_RO` and recreate brain-assist (it falls back to the full token at once); the row
`internal-services-ro` can be revoked from the dashboard.

### Stage 2 - one token per consumer (low risk, enables everything after)

- brain-assist, nginx, ingest, eri-mcp and the contacts sync each get their own registered token (names added to
  `BRAIN_SERVICE_TOKEN_NAMES` where they need `/v1/internal/*`); `BRAIN_REST_TOKEN` stays as the fallback until
  every consumer has its own.
- Why: today nginx and brain-assist cannot be narrowed differently because they hold the same secret; a leak cannot
  be revoked without breaking all; `last_used_at` per consumer gives the real usage evidence for stages 3-4.
- nginx: its token can be the read-only one on the locations that proxy GET-only routes.
Acceptance: each container works with only its own token (CI install smoke with the fallback removed); a revoked
consumer token breaks only that consumer. Rollback: re-point the env var to `BRAIN_REST_TOKEN`.

### Stage 3 - the person, from the principal, in user-driven calls (closes 1.1)

- brain-assist sends, for a call driven by a request, the vouched identity (`X-Forwarded-Email` +
  `X-Brain-Proxy-Secret`) of the **principal of that request**, plus the space header when in a space. The core's
  existing `_from_identity` then narrows the actor to that person's scopes (self, family, agents, granted).
- Needs `BRAIN_TRUST_IDENTITY_HEADER=1` on eri-brain-api and eri-rag-api and a registry email for every person
  (agents and space scopes need their own handling: a space turn already narrows by header).
- Roll out in observe mode first: the core logs (does not refuse) when a call's named `user_id` is outside the
  header person's scopes; zero hits over a week of real use, then enforce.
Acceptance: a test that a tool call with a forged `user_id` for another person is refused by the core; no
`principal`-less call left in user-driven paths (a lint over `assist/` calls into `brain.*`).
Rollback: a flag in brain-assist to stop sending the identity (the service token still works).

### Stage 4 - narrowed tokens for background jobs

- Jobs that run for one person (schedules, follow-ups, stored principals rebuilt by `recheck`, mail/WhatsApp
  handlers) use a per-person token (`user_scope` = the person, existing minting route) or stage 3's header with the
  stored person. Jobs that really act for everyone (briefings, retention, birthdays) get a named token with the
  explicit list of scopes they need, not `all`.
Acceptance: each job class listed with its scope set and a test per class; none holds `all`.
Rollback: per job class, back to the service token.

### Stage 5 - retire `all` from brain-assist

- Only ingest, the admin tooling and a few named jobs keep `all`. brain-assist has no all-scope token; the threat
  model C4 row and `assist/brain.py` header are rewritten to say so, and a CI test fails if a new `_req` path is
  added without a principal.
Acceptance: brain-assist boots and passes its e2e with `BRAIN_REST_TOKEN` absent from its environment.
Rollback: restore the variable; stage 2 keeps the token registered for exactly this.

## 4. Order by risk and value

1 (done: cheap, no behaviour change when off, integrity) -> 2 (prerequisite, evidence) -> 3 (the real fix, needs
observe mode) -> 4 -> 5.
