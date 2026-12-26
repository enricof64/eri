# The token model for agents: scope, expiry, idle timeout, limits

Design note. **Status (2026-12-24):** the defaults below that concern `mcp_tokens` are implemented: expiry 90 days, idle timeout
90 days (`idle_days`, migration 0037), `first_used_at` with a first-use push, and re-authentication to mint a wide token. See
"Implemented" at the end. The presets, `mail.*` words, per-token limits and the DAV table are still open.

The question: when a person hands an agent (an MCP client, a coding assistant, a phone app, a DAV device) a bearer token, what is the
smallest, easiest-to-explain set of permissions it can carry, and how long does it live? ERI already has two token families. This
note maps a "per-token permission, expiry, idle timeout, limits" model onto them without a third one.

## What exists

| | `sbmcp_` (Brain / Coding MCP, REST) | `erip_` (CalDAV / CardDAV devices) |
|---|---|---|
| Table | `mcp_tokens` (hash only; SHA-256) | `pim.device_token` (hash only; BLAKE3) |
| Scope | `user_scope` (`@me`, a person, a group, `all` for admins), or an agent scope, or a work space + project | one person, scope `pim` only |
| What it may call | `capabilities` (space-bound tokens only): `memory.*`, `tickets.*`, `docs.*`, `code.read`, `code.capture`; `NULL` = the role decides | everything the DAV listener serves for that person |
| Expiry | `expires_at` (default 90 days at creation, `0` = never; capture tokens max 365 days) | none |
| Idle timeout | none | none |
| Last use | `last_used_at` (stamped on verify) | `last_used_at` (stamped at most once a minute) |
| Revoke | delete the row (UI, `DELETE`) | `revoked_at` |
| Who may mint | an actor, never more than they have; a space token cannot mint | the person, from the settings |
| Limits | per agent policy `max_writes_10m` in the ticket gateway; services have their own flood caps (429) | rate limits and a failure lock-out in the DAV listener |
| Verdict | `brain_core.auth.tokens.verdict()`, one pure function, golden vectors in `shared/authz-golden/` | `eri-pim` `dav/auth.rs` |

The agent rules that are already hard-wired and must not move: an agent never sends mail and never deletes; sending is a card plus
an undo; the invitation gate accepts only a person's own action (`docs/dev/eri-pim.md`, "Scheduling and invitations").

## The model, as a set of defaults and a few new fields

1. **A token is created from a preset, not from a form of checkboxes.** Presets are named by what the person wants to say:
   *read*, *read and draft*, *read and organise* (labels, move, archive: never delete), *capture only*. The default is *read and
   draft*. A permission that changes or removes data (organise, delete) is never preselected and is not offered to an agent token
   at all when the product rule says "never" (send, delete). The preset is stored as the `capabilities` array that already exists.
   For mail this needs the vocabulary extended: `mail.read`, `mail.draft`, `mail.organize` (no `mail.send`, no `mail.delete`
   exist, so no token can carry them: the rule is enforced by the absence of the word, which `capabilities.clean` already rejects).
2. **Widening asks again.** A token that gets a wider preset than its issuer's session default, or any token created for `all`,
   needs a recent authentication (the session's `auth_time` within the last few minutes), not just a live session. This is the
   "ask for the password again" of other systems, expressed in terms of ERI's OIDC sessions.
3. **Expiry is chosen from a short list**: 7, 30 or 90 days, default 30 for an agent token; `never` stays possible only for the
   service tokens that the stack registers itself (`internal-services`, `internal-services-ro`). Today's default is 90: shortening
   it is a decision for the owner, see below.
4. **Idle timeout.** A token not used for N days stops working (default 90 for an agent token, off for service tokens). The check
   is "`last_used_at` older than N days" at verify time; a token that was never used counts from `created_at`. A used token
   is re-stamped at most once a minute (as the DAV listener already does), so the write load does not grow.
5. **A person is told.** The first use of a token (and a use after the idle period was almost reached) sends one push through
   `notify()`: "agent <name> connected" with the name of the token, never its content. Revoking is one tap from the notification.
6. **Per-token limits** (reads per minute, writes per hour) live in the service that serves the token, as `max_writes_10m` does in
   the ticket gateway; the default is generous for reads and tight for writes. A token over its limit gets a 429 with a stable code.
7. **Logs hold no content.** A request log line for a token carries the token name, the route and the status, never a body, a query
   or a subject. (The REST front door already logs without bodies; this is a rule to keep, with a test per new service.)
8. **Untrusted text stays marked.** Text an agent reads from outside (a mail body) is wrapped by `untrusted.wrap_untrusted`, which is
   deterministic on purpose (the loop guard compares it). What is missing is only a check that a marker inside the content is
   escaped, so a mail cannot close the marker itself; that is a test, not a new design.

## Where each field lives

| Field | `mcp_tokens` | `pim.device_token` |
|---|---|---|
| preset / capabilities | exists (`capabilities`), extend the vocabulary with the `mail.*` words | one capability today (`pim`); keep, add `pim.read` as a read-only device (a calendar subscription) |
| `expires_at` | exists | add (nullable; default 90 days from the settings page, never for existing rows) |
| `idle_days` | add (nullable integer) | add (nullable integer) |
| first-use notification | stamp `first_used_at` (new nullable column) | same |
| limits | per service, not stored per token | already in the listener |

## What is small and what is not

- **Small, safe, can go first:** the preset list and the default in the token-creation UI and API (no new column: it writes
  `capabilities` and `expires_days`); the `mail.*` vocabulary words; the log-content test; the marker-escape test.
- **Small but touches a shared contract:** `idle_days` and `first_used_at` on `mcp_tokens`. Every reader of the table goes through
  the SQL ladder in `brain_core.auth.tokens` (`TOUCH_SQL`, `READ_SQL`, with fallbacks for older schemas) and the verdict has golden
  vectors in `shared/authz-golden/`. Adding a column means one more rung in the ladder, new vectors, and a migration; it is a PR of
  its own and it is what was *not* done here, to keep the shared verdict untouched.
- **A DAV-side migration:** `expires_at`, `idle_days` and `first_used_at` on `pim.device_token` (next migration number after 0036),
  with the checks in `dav/auth.rs`. Independent of the above.
- **Not a token matter:** "a tool that sends only drafts created by an agent". ERI's rule is stricter (the agent never sends), so
  there is nothing to add.

## Decisions for the owner

1. Is the default lifetime of an agent token 30 days (shorter, more re-issuing) or stays 90?
2. Idle timeout default of 90 days for agent tokens, off for service tokens: agreed?
3. Is a push on the first use of a token wanted for every token, or only for agent tokens (not for the phone app's own)?
4. Should widening a token (or any `all` token) require a recent re-authentication? It changes the flow of the settings page.
5. Order: the preset/default change first (no schema change), the `idle_days` column afterwards as its own PR?

## Implemented (migration 0037, `brain_core.auth.tokens`)

- **Columns** on `mcp_tokens`: `idle_days integer` (NULL = none) and `first_used_at timestamptz`; both nullable, additive, with a
  rollback. Existing rows keep `idle_days` NULL (they never idle) and get `first_used_at` backfilled, so the upgrade locks nobody out
  and announces nothing. New tokens get `idle_days = ERI_TOKEN_IDLE_DAYS` (90) unless the request says otherwise (`0` = none).
- **Idleness is decided in the lookup SQL**, next to `expires_at`: `idle_days IS NULL OR COALESCE(last_used_at, created_at) +
  idle_days days > now()`. The SQL ladder gets one more rung on top (0037, then 0009, 0006, original columns); the REST front door
  (`shared/rest_auth.py`) has the same predicate with the same fall back on a missing column. `ERI_TOKEN_IDLE_CHECK=0` removes it
  (break-glass).
- **The verdict itself is unchanged** and so is its Rust mirror (`eri-authz`): it reads columns 0-5, the touch rung appends a 7th
  (`first_use`) which it ignores. `shared/authz-golden/verdicts.jsonl` has vectors with the 7- and 9-column rows to pin that, and both
  implementations replay them.
- **First use**: the touch statement stamps `first_used_at` and returns `first_used_at = last_used_at` (true only on the first use);
  `eri-brain-api` then posts one `/v1/internal/notify` to the token's owner (brain-assist `notify()`), off the request path.
  Decision 3 is `ERI_TOKEN_FIRST_USE_NOTIFY` (`all`, `agents`, `off`); the default is `all`.
- **Widening needs a fresh, person-only authentication**: tokens are immutable, so "widening" means minting a scope-`all` token. It
  needs an OIDC session whose `X-Forwarded-Auth-Time` is within `ERI_TOKEN_REAUTH_WINDOW_S`, or the admin secret (break-glass); a token,
  the LAN or an impersonation never qualifies. `ERI_TOKEN_REAUTH=log` (default) only warns, so turn on `enforce` after the proxy sends
  the header. A future "edit token" route must call `widening_reauth_problem` too.
- **Not done**: `pim.device_token` (`erip_`): its verdict is a separate Rust listener check, a separate migration (after 0036 and 0037)
  and not a shared contract, so it stays its own PR. Decision 1 (30 days) is not taken: the default stays 90.
