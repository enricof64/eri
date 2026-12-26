# Second factor: setup, policy, recovery, break-glass

ERI does not implement login: your identity provider does (`docs/deploy/oidc.md`). The best second factor is therefore the
provider's own (a passkey, or its second step). ERI adds two things around it, both **off by default**:

1. It **reads** whether the provider proved a second factor (`amr` / `acr` in the verified token) and does not ask a second time.
2. Where the provider cannot say so, an **ERI-held second factor** (an authenticator-app code, RFC 6238, plus single-use recovery
   codes) is the step-up for the actions that hand out lasting access: signing an app or the CLI in, creating a token.

Design and reasoning: `docs/dev/auth-second-factor.md`. Every entry point and what it needs: `docs/dev/auth-surfaces.md`.

## 1. Before you turn anything on

- An encryption key must exist (`CONNECTOR_KEY` or `CONNECTOR_KEY_FILE`, `docs/deploy/backup-restore.md`). The authenticator secret
  is sealed with it; without a key enrolment answers 503 `2fa.no_key` and nothing is stored in the clear. Back the key up with the
  database: a restored database without its key leaves every enrolment unreadable (people enrol again; see section 5).
- Apply the database migration `0040_user_second_factor` (a new table, nothing else changes; rollback in
  `packages/brain_core/db/rollback/`). Nobody is enrolled by it and the policy stays `off`.
- Know your break-glass (section 5) **before** you enforce.

## 2. Enrol (every person, any time)

Open `/second-factor.html` on the dashboard (signed in as usual), press **Set up**, scan the square with an authenticator app (or
type the key), enter the 6-digit code, press **Confirm**. Save the ten **recovery codes**: they are shown once, each works once.
The page never stores the key or the codes. The same page verifies, regenerates the codes or turns the factor off.

## 3. The policy (administrators)

`GET/PUT /v1/admin/auth/2fa-policy` with `{"mode": "off|admins|all", "grace_days": 7}`.

| Mode | Who needs a satisfied second factor |
|---|---|
| `off` (default) | nobody |
| `admins` | administrators |
| `all` | everyone |

"Satisfied" means: the provider proved a strong factor (a trusted `amr`/`acr`, section 4), **or** the person verified an ERI code in
the last `ERI_2FA_STEPUP_S` seconds (300). With the policy on:

- **Creating a token** (web) needs it; so does **signing an app or the CLI in** (`POST /v1/auth/exchange`): a person without
  an enrolment is told to enrol first (`auth.second_factor_enrol`), one with an enrolment sends the code as `second_factor`
  (`auth.second_factor_required`). **Whoever logs in afterwards is forced to enrol before getting a new credential.** Existing
  device tokens keep working until they expire.
- During the **grace period** (`grace_days` from the moment the policy is switched on) nothing is refused: the server only
  logs that the person would have been asked. Use it so people can enrol before the door closes.
- **Turning the policy on is refused** unless you, the acting administrator, already satisfy it (`2fa.admin_must_satisfy`): you
  cannot lock yourself out. Turning it off needs a recent verification too.
- The **admin secret** (`X-Admin-Token`) is no longer treated as a fresh strong authentication while the policy is on.
- Wrong codes: 5 in 10 minutes, then a lock of 1, 2, 4 ... seconds (at most 1 h) for that person; answer 429 with `Retry-After`.
  A wrong *first* factor never counts against a person, so a stranger cannot lock the owner out.

## 4. Let ERI see the provider's factor (optional, recommended)

The apps and CLI path already sees the verified claims. For the **web** path, the proxy must forward them. Configure the proxy to
send two headers from the verified token, and make the edge **strip them from inbound requests** (the same rule as every
`X-Forwarded-*`, `docs/deploy/reverse-proxy.md`):

| Header | From | Used for |
|---|---|---|
| `X-Forwarded-Amr` | the `amr` claim (comma separated) | is a second factor proven? |
| `X-Forwarded-Auth-Time` | the `auth_time` claim (epoch seconds) | how recent (also the token-widening step-up) |

With oauth2-proxy this is its "inject request headers from claims" option of the alpha configuration; check the exact key name
against the version you run. A header is believed only on a request the resolver took as the proxy's (an OIDC person) **and** only when `ERI_TRUST_AUTH_TIME_HEADER=1` is set, which states that your edge strips any client-sent value; without it the time is treated as unknown. A missing
claim means "unknown", never "strong". `amr` values that count: `mfa`, `otp`, `hwk`, `fido`, `pop`, `sc` (override with
`ERI_2FA_TRUSTED_AMR`, `ERI_2FA_TRUSTED_ACR`). Ask your provider to require a passkey and to emit `amr`.

## 5. Recovery and break-glass

| Situation | What to do |
|---|---|
| Lost the phone, have recovery codes | enter a recovery code instead of the 6-digit code, then enrol again |
| Lost both | an administrator: `POST /v1/admin/auth/2fa/<user>/disable`, or the host command below |
| The administrator is locked out | on the host, from the stack folder: `scripts/eri-admin 2fa-disable <user_id>` (runs `python -m brain_api.admin_cli` in the `eri-brain-api` container, removes that person's factor, one audit row). Check first with `scripts/eri-admin 2fa-status <user_id>` |
| Everything is wrong | set `ERI_2FA_ENFORCE=0` in the environment and restart `eri-brain-api` and `brain-assist`: the policy is treated as off, whatever is stored |
| Restored a database without its key | enrolments cannot be opened: `2fa-disable` each person (or drop the rows), they enrol again |

Audit: every event (enrol, code ok/bad, locked, disabled, policy change, break-glass, step-up) goes to the admin audit trail with
ids only, never a code or a secret.

## 6. Roll back

Switch the policy to `off` (or `ERI_2FA_ENFORCE=0`), then, if you want the table gone,
`packages/brain_core/db/rollback/0040_user_second_factor.sql`. Nothing else depends on it.

## 7. The admin secret

Independently of the policy (`docs/dev/auth-surfaces.md`, row 7): `BRAIN_ADMIN_TOKEN` is refused from any public source address
unless `BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC=1`, and each use is logged. Leave it empty on a host that is reachable from the internet.
