# Second factor for ERI: design

Design note, 2026-12-24. Status: **decided 2026-12-24: options A + C, built with every switch off (operator guide: `docs/operate/second-factor.md`).** Where this note and the code differ, the code and the guide win; known differences: the policy is stored in `brain_settings` (`auth_2fa`) and pinned by `ERI_REQUIRE_2FA`, the host command is `scripts/eri-admin`, the enrolment page is `/second-factor.html`. Input: [`auth-surfaces.md`](auth-surfaces.md), whose main finding is that
ERI implements **no login of its own**: people are authenticated by an identity provider (IdP) and ERI reads the result. This note
therefore asks two different questions and keeps them apart:

- **Q1. Who proves the person is who they say?** The IdP. The strongest, cheapest answer is "the IdP requires a passkey or a second
  factor for everybody", with ERI *checking* that it did.
- **Q2. Where does ERI itself need a stronger proof than "a live session"?** At the few actions where a stolen session or token would
  do lasting damage: minting or widening a token, changing authentication settings, administration. For these ERI needs a *recent
  and strong* authentication, from the IdP or, where the IdP cannot supply one, from a factor ERI holds itself.

Everything below is a default-off addition; with no setting changed, today's behaviour is exact.

## 1. Principles

1. **Do not add a second login to ERI.** A second door is a second thing to attack. The factor ERI holds is used for *step-up and
   policy fallback*, never as a way to sign in without the IdP.
2. **Trust the IdP's factor when it proves one; ask only when it did not.** No double prompt for a person who just used a passkey.
3. **Fail open for the owner, closed for strangers.** Every new check ships `off`; enforcement is a setting with a grace period and a
   break-glass; a lock-out never applies to the break-glass path.
4. **Secrets sealed with the existing mechanism** (`connector_crypto`: AES-GCM, key from `CONNECTOR_KEY(_FILE)`, rotation by adding a key line to the keyring). No new key, no new dependency.
5. **Ids only in logs and audit.** Never a code, a secret, a recovery code, an otpauth URI.

## 2. Factors

| Factor | Use | Notes |
|---|---|---|
| IdP passkey / MFA | primary and preferred | Seen through `amr` / `acr` (section 4). Costs ERI nothing. |
| WebAuthn passkey held by ERI | a later option | Needs a maintained, permissively licensed relying-party library; **none is in the lockfiles today**, so it is not part of the first build. A deployment that wants passkeys gets them at the IdP, which already implements them. |
| TOTP (RFC 6238) | ERI-held fallback | HMAC-SHA1 is the interoperable default for authenticator apps (SHA-256 optional), 6 digits, 30 s step, window +-1 step, secret 20 random bytes. Standard library only (`hmac`, `hashlib`, `secrets`, `struct`). Reference for the conventions: the Rust helper in `eri-files-hostro` (`authn.rs`), which already refuses a counter at or below the last accepted one. |
| Recovery codes | with TOTP | 10 codes of 10 characters from a 32-letter alphabet without look-alikes, shown once, stored as a salted hash (never recoverable), each works once, regenerate invalidates the old set. |

## 3. Per-user enrolment and storage

New table `user_second_factor` (owned by eri-brain-api, which owns user and token tables; one additive migration, with a rollback that
drops only this table and the settings keys):

| Column | Meaning |
|---|---|
| `user_id` | registry user (lowercase), primary key |
| `totp_secret_sealed` | `connector_crypto.seal(...)`, AAD = owner `user_id`, row key `second_factor`, field `totp_secret` |
| `last_counter` | highest accepted TOTP counter (replay protection, section 6) |
| `recovery_hashes` | array of salted hashes of unused codes |
| `enrolled_at`, `confirmed_at` | a secret is inert until one correct code is shown (confirmation) |
| `failed_count`, `locked_until` | lock-out state (section 6) |

Enrolment flow in the web settings: *start* (server generates the secret and returns the `otpauth://` URI over TLS, once) -> the page
renders the QR **client side** and shows the manual key -> the person types one code -> *confirm* stores `confirmed_at` and returns
the recovery codes **once**. The URI and the codes are never logged, never put in a URL, and the response carries `Cache-Control:
no-store`. Abandoned (unconfirmed) enrolments are purged after 15 minutes. Disabling needs a step-up (section 7).

## 4. Composition with the IdP

The decision is a pure function, `second_factor_satisfied(claims_or_session, policy, user) -> allow | need_enrol | need_code`.

- **Rows where claims are visible** (app and CLI exchange `POST /v1/auth/exchange`, the MCP OAuth front): read the verified JWT.
  Satisfied when `amr` contains a value that names a second factor or a phishing-resistant method (`mfa`, `hwk`, `swk` with `user`,
  `otp`, `pop`, `fido`; the accepted list is a setting, default conservative) **or** `acr` equals a configured value
  (`ERI_2FA_TRUSTED_ACR`). A missing claim is **not** a pass: an IdP that does not emit `amr` is treated as "unknown", and then the
  policy applies as if no second factor was proven. `auth_time` gives the age of that authentication.
- **The web UI** goes through oauth2-proxy, which forwards only the e-mail (and, by an existing convention, `X-Forwarded-Auth-Time`
  where the proxy sets it, see `ERI_TOKEN_REAUTH_WINDOW_S`). To make the IdP's factor visible the proxy must also forward the claim,
  e.g. an extra header carrying `amr`, set by the proxy from the verified token and **stripped on inbound** like every other
  `X-Forwarded-*` (the `reverse-proxy.md` rule). This is a documented, optional operator step; until it is done the web UI is
  "unknown" and the ERI-held factor applies.
- **Never trust a client-supplied claim.** Only a value ERI verified itself (JWT signature) or a header set by the trusted proxy on
  the unpublished listener counts.
- **A passkey login at the IdP is the common case for the owner**, so with the claim visible the TOTP path is never asked of them.

## 5. Policy

Instance setting `auth.require_2fa` in `instance_settings` (admin only, audited):

| Value | Meaning |
|---|---|
| `off` (default) | nothing changes |
| `admins` | administrators must have a satisfied second factor |
| `all` | everyone |

Companions: `auth.require_2fa_grace_days` (0 = immediate; default 7 when the policy is first turned on: people keep working and are
**nagged** at each sign-in, then blocked at the end of the window), `auth.2fa_trusted_amr` (list). Enforcement point: the moment a
session or device token would be *granted* (exchange, token mint) and at the sensitive actions of section 7. The person is not
logged out of what they already have; the **next** sign-in is forced through enrolment first ("any user who logs in afterwards is
forced to enrol it first"). Existing device tokens keep working until they expire, unless `auth.require_2fa_revoke_old=1` is set.

**Safety rails:** turning the policy on is refused unless the acting administrator already satisfies it (you cannot lock yourself
out), and unless at least one administrator has a recovery path (section 8).

## 6. Rate limits, lock-out, replay

- A code is accepted once: `counter > last_counter`, compare in constant time, update `last_counter` in the same transaction as the
  check (no race between two concurrent submissions).
- Failures per user: 5 in 10 minutes, then lock with **exponential backoff** (1, 2, 4 ... capped at 1 hour). Failures per IP: the
  existing per-IP limiter of the exchange route. A wrong *first* factor never counts against the user (so an outsider cannot lock
  the owner out), the same rule `eri-files-hostro` follows.
- Recovery codes share the same counters; a used code is removed in the same transaction.
- The lock never blocks break-glass (section 8).

## 7. Step-up (recent authentication)

A *step-up* is a short-lived marker (default 5 min, `ERI_TOKEN_REAUTH_WINDOW_S` today) saying "this session just proved a strong
factor". It is required for: minting or widening a token (extends the existing `widening_reauth_problem`, which today checks only
recency), creating a token for `all`, changing `auth.*` settings, disabling or re-enrolling a factor, regenerating recovery codes,
user and administrator management, exporting data. Strong means: an IdP authentication with a trusted `amr` and a fresh `auth_time`,
or a correct ERI-held code. The existing modes `log` -> `enforce` carry over: first it warns, then it blocks.

## 8. Break-glass and recovery

1. **A person loses the device:** a recovery code, once; then re-enrol.
2. **A person loses the codes too:** an administrator disables the factor for that user (audited, with a step-up). The next sign-in
   forces re-enrolment.
3. **The administrator is locked out:** a documented host command run on the server, not an HTTP route:
   `eri-admin 2fa-disable <user_id>` (reads the same database, writes one audit row, prints nothing secret). Possession of the host
   is the authority, as with the admin secret today. It also resets `locked_until`.
4. **Policy emergency:** `ERI_2FA_ENFORCE=0` in the environment forces enforcement off regardless of the stored setting (the same
   pattern as `ERI_TOKEN_IDLE_CHECK=0`).

## 9. Audit events (ids only)

`2fa.enrol_started`, `2fa.enrol_confirmed`, `2fa.disabled` (with actor id and target id), `2fa.code_ok`, `2fa.code_bad`,
`2fa.recovery_used` (count left, not the code), `2fa.locked`, `2fa.policy_changed` (old -> new), `2fa.breakglass`, `2fa.step_up`.
They go to the existing `brain_admin_audit` trail, which the person concerned can read. Fields: event, actor id, target id, time,
source class (not the full address). Never a code, a secret, an URI.

## 10. Where the first build hooks in

Because there is no local login, the implementation needs one explicit decision from the owner before code is written:

- **Option A (recommended):** an *ERI-held TOTP as the step-up factor* (section 7) plus the policy gate on `POST /v1/auth/exchange`
  and the token-mint routes, reading `amr`/`acr` from the verified JWT. No new login. Small, and it covers exactly the entry points
  that hand out long-lived credentials.
- **Option B:** a *local-credential provider* (type `password`, via the existing `ERI_AUTH_PLUGINS` extension point) for installs
  with no IdP, with TOTP mandatory on it. This is a new login door and a new thing to harden; only worth it if a deployment truly
  has no IdP.
- **Option C:** no ERI code: require the second factor at the IdP and set the proxy to forward `amr`; ERI only *checks* (a pure
  function and a banner "your sign-in did not use a second factor").

A and C compose; B is separate. **Build order:** (1) the pure module (TOTP, recovery codes, lock-out, the satisfied-function) with
RFC 6238 vectors, no wiring, flags off; (2) storage and the enrolment API; (3) policy and enforcement at the exchange and the token
mint; (4) the settings page and the runbook. WebAuthn held by ERI stays out until a suitable library is vetted.

## 11. Tests required

RFC 6238 vectors (SHA-1 table, 8-digit reference values and the 6-digit truncation), drift window, replay of a used counter,
concurrent double submit, backoff schedule, recovery code single use and regeneration, sealed-at-rest round trip and key rotation,
policy matrix (`off|admins|all` x satisfied/unknown/none x grace), "cannot enable the policy if you do not satisfy it", migration up
and down, no secret in any log line (a test that greps captured logs), break-glass idempotence.
