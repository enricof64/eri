# OIDC login with oauth2-proxy

ERI does not implement login. It reads an identity that an
authenticating proxy asserts in front of it —
[oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy) in every deployment
described here — and looks that identity up in its own user registry.

Read [`reverse-proxy.md`](reverse-proxy.md) first. This document assumes you
already know that identity is believed only on the dashboard's unpublished port
`8770`, and that the edge strips inbound `X-Forwarded-*`. Without those two
things, everything below is decoration on an open door.

---

## 1. What actually decides who you are

The chain has exactly three links, and each one can fail in a way that looks
like a different problem:

```
provider  ──JWT──▶  oauth2-proxy  ──X-Forwarded-Email──▶  nginx :8770  ──▶  eri-brain-api
  email claim         cookie session        overwritten on :8769         registry lookup
```

1. **The provider** issues a token containing an `email` claim.
2. **oauth2-proxy** validates it and sets `X-Forwarded-Email` on the upstream
   request. `--pass-user-headers` and `--pass-basic-auth` are both `true` by
   default in oauth2-proxy v7, so this happens whether or not you asked for it
   ([`docs/identity/oauth2-proxy.md`](../identity/oauth2-proxy.md)).
3. **eri-brain-api** reads that header *only* if `BRAIN_TRUST_IDENTITY_HEADER=1`
   ([`packages/brain_core/auth/actor.py`](../../packages/brain_core/auth/actor.py) ·
   `ActorResolver._from_identity()`)
   and resolves it against `brain_users.emails`, case-insensitively, skipping
   deactivated accounts
   ([`actor.py`](../../packages/brain_core/auth/actor.py) · `Registry.by_email()`).

**The email is the join key. Nothing else is.** Not the subject, not the
username, not a group claim. If the address in the token is not on a user row,
the request is rejected with 403 and there is no fallback to the admin token —
that is deliberate, because a silent fallback would be a promotion disguised as
a graceful degradation
([`actor.py`](../../packages/brain_core/auth/actor.py) · `_from_identity()`,
the `raise HTTPException(403, …)` branch).

`is_admin` comes from `brain_users.is_admin`, never from a claim
([`actor.py`](../../packages/brain_core/auth/actor.py) · `_from_identity()`
builds the `Actor` with `is_admin` read from the registry row). There is no
group-to-role mapping in this project: creating a user and marking them
administrator is done in the dashboard, not in the identity provider.

---

## 2. The oauth2-proxy container

If the repository ships a `docker-compose.yml` with an `auth` profile, that
service is already configured this way — in the `OAUTH2_PROXY_*`
environment-variable form rather than as CLI flags. The two are the same
contract; the flag form is used below because it is what
[`docs/identity/`](../identity/) records and what `docker inspect` shows.

```yaml
  brain-auth:
    # Pin a version >= 7.15.2. See §5.4 — this is not cosmetic.
    image: quay.io/oauth2-proxy/oauth2-proxy:v7.15.2
    command:
      - --http-address=0.0.0.0:4180
      - --reverse-proxy=true

      # ── provider ──────────────────────────────────────────────────────────
      - --provider=oidc
      - --oidc-issuer-url=https://auth.example.org      # see §4 per provider
      - --client-id=${OIDC_CLIENT_ID}
      - --client-secret=${OIDC_CLIENT_SECRET}
      - --redirect-url=https://brain.example.org/oauth2/callback
      - --scope=openid profile email
      - --code-challenge-method=S256
      - --skip-provider-button=true

      # ── the line that makes the whole scheme work ────────────────────────
      # 8770 is NOT published on the host, so nginx knows that whatever
      # arrives there came through authentication.
      - --upstream=http://eri-brain-dashboard:8770

      # ── identity towards the upstream: explicit, not inherited ────────────
      - --pass-user-headers=true         # X-Forwarded-User/-Email/-Groups
      - --pass-basic-auth=false          # see below
      - --skip-auth-strip-headers=true   # erase the client's own X-Forwarded-*
      - --prefer-email-to-user=true      # readable logs, not an opaque subject
      - --set-xauthrequest=true          # optional cross-check header

      # ── session ───────────────────────────────────────────────────────────
      - --email-domain=*                 # authorisation is the registry's job
      - --cookie-secret=${BRAIN_COOKIE_SECRET}   # openssl rand -base64 32
      - --cookie-secure=true
      - --cookie-expire=720h
      - --cookie-refresh=30m
```

**Rotating refresh tokens and `--cookie-refresh`.** With the default cookie session store the whole session, refresh token included,
lives in the cookie. When the provider rotates refresh tokens (each one works once, or for a short grace period), every client that
holds a COPY of the cookie (a second browser, the desktop app's background requests, a script) competes for the same token: the first
to refresh wins, the others send a dead token, the proxy answers `invalid_grant` (log: «Fatal refresh error … clearing session») and the
person is asked to sign in again, typically after the first 30 minutes (`--cookie-refresh`) away. The desktop app now stores the
renewed cookie of its own background requests (SPEC §764), but two independent clients can still race. The robust setting is a
server-side session store, so the cookie is only a ticket and the proxy refreshes under a lock:
`--session-store-type=redis` with `--redis-connection-url=…` (a small private Redis on the proxy's own network). Check with
`docker logs <proxy> | grep invalid_grant`: a steady trickle of them is this problem.

Why these, beyond the obvious:

| Flag | Reason |
|---|---|
| `--upstream=…:8770` | Points at the port that believes identity. Pointing it at `8769` produces a system that logs in and then treats everyone as the administrator ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). |
| `--pass-basic-auth=false` | Left `true`, oauth2-proxy sets `Authorization: Basic …`. The `/api/` location overwrites it with the service bearer, but any route that does not would forward that Basic upstream ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). |
| `--skip-auth-strip-headers=true` | Already the default; it deletes identity headers the client sent. It is the second line of defence behind the edge strip, not a replacement for it. |
| `--prefer-email-to-user=true` | Cosmetic here — the binding is on `X-Forwarded-Email` regardless — but it keeps a readable address in the logs instead of a provider UUID ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). |
| `--email-domain=*` | Authorisation is not oauth2-proxy's job in this design: an authenticated address that is not in `brain_users` gets a 403 from the API anyway. Restricting the domain here as well is a reasonable belt-and-braces choice; restricting it *instead* is not, because it grants everyone in the domain. |
| `--reverse-proxy=true` | Required so oauth2-proxy builds correct redirect URLs behind TLS termination. It is also a precondition of GHSA-7x63-xv5r-3p2x — see §5.4. |

**Do not add `--skip-auth-route`.** §5.4.

---

## 3. Scopes: two different mechanisms, easy to confuse

The dashboard and the MCP servers resolve an email to a scope set by **different
code paths**, and only one of them uses `OIDC_SCOPE_MAP`.

### 3.1 Dashboard and REST API — registry only

`X-Forwarded-Email` → `Registry.by_email()` → `Registry.expand_scopes()`
([`actor.py`](../../packages/brain_core/auth/actor.py) · `Registry.by_email()`
and `Registry.expand_scopes()`). Visibility comes
from grant rows in `brain_scope_grants`, one per relationship:

| `mode` | Meaning | Note |
|---|---|---|
| `member` | the subject belongs to a shared container (`family`) | grants the container, **not** the other members |
| `reader` | the subject may read another account's data | granted one person at a time; this is how an agent becomes visible |

Neither is transitive
([`packages/brain_core/scopes/README.md`](../../packages/brain_core/scopes/README.md)).
`OIDC_SCOPE_MAP` has no effect on this path at all. If you set it and wonder why
the dashboard ignores it, this is why.

### 3.2 MCP servers — registry first, `OIDC_SCOPE_MAP` as fallback

The MCP servers (`eri-brain-mcp`, `eri-coding-mcp`) can accept provider JWTs
directly, with `AUTH_MODE=oidc` or `oidc-direct`
([`shared/brain_oauth.py`](../../shared/brain_oauth.py)). There the email
comes out of the JWT and `_email_scopes()` resolves it
([`shared/brain_auth.py`](../../shared/brain_auth.py)):

1. `GET /v1/users/by-email/{email}` on eri-brain-api — the registry, authoritative,
   cached 60 s;
2. if that returns nothing, `OIDC_SCOPE_MAP`;
3. if the address is not in the map either, `OIDC_DEFAULT_SCOPE`.

Syntax ([`brain_auth.py`](../../shared/brain_auth.py)):

```
OIDC_SCOPE_MAP=alice@example.org=alice+assistant,bob@example.org=bob
OIDC_DEFAULT_SCOPE=alice
```

Comma between entries, `=` between address and scope set, `+` between scopes.
The **first scope in a set is the primary** — the one used when a request asks
for a `user_id` outside the set. Matching is lower-cased on both sides.

> [!NOTE]
> **Left unset, `OIDC_DEFAULT_SCOPE` follows `BRAIN_DEFAULT_USER`**
> ([`brain_auth.py`](../../shared/brain_auth.py), `_OIDC_DEFAULT_SCOPE`). Until
> 2026-08-13 it fell back to a user id from the author's installation instead —
> a nonexistent account anywhere else, and the destination of every
> authenticated-but-unmapped identity. Set it explicitly anyway, to your
> least-privileged account, or make sure every address is in the registry so
> the fallback is never reached: an identity that resolves to *something* is
> harder to notice than one that resolves to nothing.

> [!WARNING]
> On the fallback path the shared scope is allowed implicitly: `_clamp()` lets a
> request for it through even when it is not in the resolved scope set, unless
> the set came from the registry (`strict=True`)
> ([`brain_auth.py`](../../shared/brain_auth.py), `_clamp`). Which scope that is
> follows `BRAIN_SHARED_SCOPE` — it was the literal `family` until 2026-08-13,
> so a deployment that renamed it lost the allowance without being told. The
> behaviour itself is unchanged: one more reason to keep every address in
> `brain_users` and never rely on the env map.

The registry path is the one to use. Treat `OIDC_SCOPE_MAP` as a migration aid
for deployments that predate the user registry.

#### Owner-only MCP tools

Being mapped to a user is not the same as being allowed every tool. Since
2026-10-11 (multi-user audit, findings 6 and 7):

- **`eri-coding-mcp` is owner-only, every tool.** The caller's *primary*
  scope must be in `CODING_OWNERS` (comma-separated, empty =
  `BRAIN_DEFAULT_USER`), or the token must have scope `all`. A family member
  mapped in `OIDC_SCOPE_MAP` for the brain MCP gets a refusal here, so the
  shared map is no longer a leak; removing them from the coding client in the
  identity provider is still good hygiene. `repo` must be a plain slug
  (`[A-Za-z0-9][A-Za-z0-9._-]*`, no `..`).
- **"Primary scope" is the token's own person**: the first part of its
  scope (`bob+family` is bob; an agent scope acts as the person who owns it;
  a work-space token is the person who issued it). Never the installation
  owner that the token verification used to report on every token. A
  deactivated person's tokens are dead at once (and deleted), and writes go
  only to the scopes a token may write: a `reader` grant is read-only.
- **`eri-brain-mcp` global layers are owner-only**: `list_projects`,
  `create_project`, `search_knowledge`, `save_note`, `append_note` (they run on
  the owner's SiYuan credentials). Gate: `BRAIN_MCP_OWNERS`, same rules.
- **Task tools are the caller's own store**: `list_task_projects`,
  `list_tasks`, `create_task`, `update_task` read and write the task store of
  the caller (CalDAV, or their own Vikunja; SPEC §36.11); a person may name
  only themselves, a service token anybody.
- **CRM tools send the caller's identity**: `list_contacts`, `get_contact`,
  `log_interaction`, `add_contact_note`, `create_reminder` take an optional
  `user_id`, clamped like every other tool; omitted, it is the caller's own
  primary scope (Monica is per user, so another person never lands in the
  owner's CRM).

A reader grant widens what a caller may *read* but never changes who the
caller *is*: the gate looks at the primary scope only.

### 3.3 The dashboard's Chat tab — brain-assist behind the same login

The Chat tab reaches brain-assist through the dashboard's nginx (`/assist/`),
never with a token in the browser. nginx adds `X-Forwarded-Email` (from port
8770 only, or `ASSIST_LAN_EMAIL` on the LAN port) and `X-Brain-Proxy-Secret`;
brain-assist believes the e-mail only together with that secret. Setup:

1. `ASSIST_PROXY_SECRET=$(openssl rand -hex 32)` in the compose `.env` — the
   compose passes it to both `eri-brain-dashboard` and `brain-assist`.
2. The e-mail resolves through `GET /v1/users/by-email` with `BRAIN_REST_TOKEN`.
   If your `BRAIN_REST_TOKEN` is not eri-brain-api's service token (an `sbmcp_`
   token is refused that route with 403), list the people explicitly:
   `ASSIST_PROXY_IDENTITIES=alice@example.org=alice+home,bob@example.org=bob+home`.
3. Optional: `ASSISTANT_NAME`, `ASSIST_REASONING_MODEL` (see `.env.example`).
   `ASSIST_LAN_EMAIL` is **off by default and opt-in on both sides**: it makes
   every LAN visitor of port 8769 chat as that person *without any login*
   (guests and IoT devices included). brain-assist accepts it only with
   `ASSIST_LAN_IDENTITY=1`, nginx marks it `X-Brain-Identity-Source: lan`, and
   that identity is never the dashboard identity (`web:`) that manages phones,
   forge tokens or paid models (SPEC §39.6). Prefer port 8770 behind the login.
4. Recreate both containers (`nginx.conf` is baked into the dashboard image).

Check: `curl -H 'Origin: https://elsewhere.example' https://<dashboard>/assist/v1/me`
must answer 403, and brain-assist reached directly with only an
`X-Forwarded-Email` header must answer 401. brain-assist repeats the Origin
check itself for the cookie identity (HTTP and the WebSocket handshake):
another site's origin gets 403 `auth.cross_origin` even if a proxy in front
forgot it; `ASSIST_ALLOWED_ORIGINS` lists extra origins. Details: SPEC §16.7,
§39.6.

---

## 4. Provider walkthroughs

Same three questions everywhere: what client to create, what redirect URI, what
claims. What differs is the issuer URL and where the email claim comes from.

For all three:

- **Client type:** confidential (client secret), authorization code + PKCE.
- **Redirect URI:** `https://brain.example.org/oauth2/callback` — the
  `/oauth2/` prefix is oauth2-proxy's default and must match `--redirect-url`
  exactly, scheme and trailing path included.
- **Scopes:** `openid profile email`.
- **Required claim:** `email`. The address must be **exactly** the one on the
  `brain_users` row; comparison is case-insensitive but nothing else is
  normalised ([`actor.py`](../../packages/brain_core/auth/actor.py) · `Registry.by_email()`).
- `groups` is optional. ERI does not read it — grants live in the
  database, not in the provider.

### 4.1 Pocket ID

The provider the author runs. Issuer is the bare base URL:

```
--oidc-issuer-url=https://auth.example.org
```

1. **Settings → OIDC Clients → Add client.**
2. Callback URL: `https://brain.example.org/oauth2/callback`.
3. Enable PKCE. Copy the client ID and secret into `OIDC_CLIENT_ID` /
   `OIDC_CLIENT_SECRET`.
4. Make sure the user account has an email address set, and that the same
   address exists on the ERI user.

If you also expose the **MCP servers** over OIDC (`AUTH_MODE=oidc` or `oidc-direct`), the
authorization, token and JWKS endpoints are resolved once at start-up by
`oidc_endpoints()` in [`shared/brain_oauth.py`](../../shared/brain_oauth.py), in this order:
the `OIDC_AUTHORIZATION_ENDPOINT`, `OIDC_TOKEN_ENDPOINT` and `OIDC_JWKS_URI` variables, then
the provider's discovery document (`<issuer>/.well-known/openid-configuration`, accepted only
if its `issuer` matches), then Pocket ID's paths (`/authorize`, `/api/oidc/token`,
`/.well-known/jwks.json`) as a last resort. A provider that publishes discovery works without
extra settings; one that does not, set the three variables. The dashboard login is separate:
it goes through oauth2-proxy and uses standard discovery.

### 4.2 Authentik

Issuer includes the application slug **and its trailing slash**:

```
--oidc-issuer-url=https://auth.example.org/application/o/second-brain/
```

1. **Applications → Providers → Create → OAuth2/OpenID Provider.**
   - Client type: Confidential.
   - Redirect URI: `https://brain.example.org/oauth2/callback` (strict match).
   - Signing key: pick your certificate — without it the JWT is unsigned and
     oauth2-proxy rejects it.
   - Scopes: the built-in `openid`, `profile`, `email` mappings.
2. **Applications → Create**, slug `second-brain`, bound to that provider. The
   slug is what appears in the issuer URL.
3. Bind the users or groups allowed to launch the application. Authentik's
   binding decides who can *log in*; the ERI registry decides who they
   *are*. Both must agree, or the user reaches a 403 after a successful login.
4. Confirm discovery resolves before touching anything else:
   `curl -s https://auth.example.org/application/o/second-brain/.well-known/openid-configuration | jq .issuer`
   The value returned must match `--oidc-issuer-url` byte for byte, trailing
   slash included; a mismatch is the single most common Authentik failure.

### 4.3 Keycloak

Issuer is realm-scoped:

```
--oidc-issuer-url=https://sso.example.org/realms/second-brain
```

(No `/auth` prefix on Keycloak 17+.)

1. **Clients → Create client**, type OpenID Connect, client ID e.g.
   `second-brain`.
2. Capability config: *Client authentication* **on** (confidential), *Standard
   flow* on, *Direct access grants* off.
3. Valid redirect URI: `https://brain.example.org/oauth2/callback`. Avoid
   wildcards — an open redirect URI on a confidential client is a real finding,
   not a style preference.
4. **Credentials** tab → copy the client secret.
5. **Client scopes** → confirm `email` is assigned as Default. Keycloak's
   built-in `email` scope maps both `email` and `email_verified`.
6. Each user needs an **Email** attribute, and it must be marked verified —
   see §5.3.
7. If you want a `groups` claim (ERI will not use it, but your other
   services might): Client scopes → `<client>-dedicated` → Add mapper → By
   configuration → Group Membership, token claim name `groups`, *Full group
   path* off.

---

## 5. Traps this project already paid for

### 5.1 Turning identity on before the proxy is in place

`BRAIN_TRUST_IDENTITY_HEADER=1` with a proxy that forwards the client's headers
is a total bypass: anyone who can reach the dashboard sends
`X-Forwarded-Email:` and becomes whoever they name. The defect is *latent*
while the flag is `0` and total the minute it is `1`.

Since 2026-12-04 the flag alone is not enough: `eri-brain-api` and `eri-rag-api` also require
`X-Brain-Proxy-Secret` (see [reverse-proxy.md](reverse-proxy.md)), so a container or LAN host that holds a
service token cannot write an administrator's address into the header. `BRAIN_PROXY_SECRET` (or the
existing `ASSIST_PROXY_SECRET`) must be set and identical in `eri-brain-api`, `eri-rag-api` and the dashboard;
the compose file already wires it.

Order of operations, from the plan that was executed in the reference deployment:

1. Strip the headers at the edge (independent, do it now).
2. Fix nginx so the client's headers are overwritten — the security fix is
   complete at this point, even if you stop here.
3. Move `--upstream` to `:8770`.
4. Verify the email on the wire matches the registry, **then** set
   `BRAIN_TRUST_IDENTITY_HEADER=1`.
5. Last, remove the admin token from the authenticated port.

### 5.2 Locking yourself out

With identity on, an email that is not in the registry means **every** request
from the public host answers 403. Not some — every one, because
`_from_identity()` raises rather than returning `None`
([`actor.py`](../../packages/brain_core/auth/actor.py) · `_from_identity()`,
the `raise HTTPException(403, …)` branch). Causes: a typo,
a different address in the provider, a user set `active=false`, an address moved
to another `user_id`.

Before flipping the flag, compare the address the provider actually sends
against the registry:

```bash
# (needs BRAIN_LAN_NARROW=0: by default the LAN port is not an administrator and gets 403)
curl -s http://192.0.2.10:8769/api/v1/users/ | jq '.results[]|{user_id,emails,active,is_admin}'
```

The three ways back in, fastest first:

1. **The LAN port is still there.** On `:8769` identity is empty by
   construction and the injected token decides. By default
   (`BRAIN_LAN_NARROW=1`, SPEC §321) it acts as the primary person and is not an
   administrator, so it cannot fix the registry; with `BRAIN_LAN_NARROW=0` it is an
   administrator and can. This is precisely why step 5 of §5.1 must not be extended to
   `8769`.
2. `BRAIN_TRUST_IDENTITY_HEADER=0` and recreate `eri-brain-api` — about a minute.
3. Postgres directly: `SELECT user_id, emails, active, is_admin FROM brain_users;`

Group and agent users (`family`, an assistant account) have no email and must
not be given one: they are scopes, not identities you log in as.

### 5.3 Unverified email

The reference configuration in [`oauth2-proxy.md`](../identity/oauth2-proxy.md)
uses `--insecure-oidc-allow-unverified-email=true`. Understand what that means
before copying it: since the email **is** the identity here (§1), accepting an
unverified one means that anyone who can self-register in your provider and type
an address into a profile field becomes that ERI user.

It is only defensible when the provider is single-admin with no self-service
registration. If your provider can issue `email_verified: false`, do not set the
flag — set the email verified in the provider instead. In Keycloak that is the
*Email verified* toggle on the user, or a mandatory verification action; in
Authentik, an email-verification stage in the enrollment flow.

### 5.4 `--skip-auth-route` and the version pin

GHSA-7x63-xv5r-3p2x affects oauth2-proxy **7.5.0 – 7.15.1** when
`--reverse-proxy` is on **and** a skip-auth rule exists. All three conditions
held here. Measured live, read-only
([`oauth2-proxy.md`](../identity/oauth2-proxy.md)):

```
$ curl -o /dev/null -w '%{http_code}\n' http://192.0.2.10:4180/api/v1/me
302                       # correct: redirect to login

$ curl -H 'X-Forwarded-Uri: /sw.js' https://brain.example.org/api/v1/me
200 {"user_id":"…","is_admin":true,"via":"admin-token",…}
```

From the internet, with no credentials, one header, full administrator — because
the nginx behind injects the admin token regardless. It has nothing to do with
`BRAIN_TRUST_IDENTITY_HEADER`: it arrives through the token door, not the
identity door.

Three remedies, and **the upgrade alone is not one of them**: from 7.15.2 the
default remains permissive for backwards compatibility, so you must also set
`--trusted-proxy-ip` to your edge proxy's address
([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). The immediate fix is
stripping at the edge ([`reverse-proxy.md`](reverse-proxy.md) §2). Dropping
`--skip-auth-route` also closes it, at the cost of the service-worker deadlock
it was added for: `/sw.js` starts answering 302 and the browser can no longer
replace a stale service worker. That is an emergency stopgap, not a
configuration.

### 5.5 `strip_forwarded()` does not protect you

`packages/brain_core/auth/headers.py` exports `strip_forwarded()`, and it is
**not called anywhere in this request path**. It exists for a hand-written gateway;
here the proxy is nginx and the cleaning is done by `nginx.conf`. Worth knowing
so you do not believe a Python function is guarding a request it never sees.

---

## 6. Verification

Same shape as [`docs/identity/verify.sh`](../identity/verify.sh), which
automates all of this. Everything below is a read-only GET.

### 6.1 The chain is complete

From a browser that has logged in, open
`https://brain.example.org/api/v1/me`. Expected:

```json
{"user_id":"alice","is_admin":true,"via":"oidc","email":"alice@example.org", …}
```

`via` is the diagnosis
([`actor.py`](../../packages/brain_core/auth/actor.py) · `_from_identity()` is
the only path that sets `via=VIA_OIDC`):

| `via` | Meaning |
|---|---|
| `oidc` | the chain works |
| `admin-token` | the header did not arrive, or `BRAIN_TRUST_IDENTITY_HEADER=0` |
| HTTP 403 `nessun utente corrisponde a …` | the header arrived, the address is not in the registry — §5.2 |

Log in as a second, non-admin user and confirm `is_admin` is `false` and the
Settings page refuses writes with 403. If it does not, the admin token is still
being injected on the authenticated port.

### 6.2 A forged header must fail

This is the test that matters, and the expected result is a **failure**.

```bash
# 1. Public host, no session, claiming to be the administrator.
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X-Forwarded-Email: alice@example.org' \
     https://brain.example.org/api/v1/me
# expected: 302 (login). A 200 is a full authentication bypass.

# 2. LAN port, forging a *different* registered user.
curl -s -H 'X-Forwarded-Email: bob@example.org' \
     http://192.0.2.10:8769/api/v1/me | jq '{user_id, via}'
# expected: {"user_id":"alice","via":"lan"}  — the LAN identity, unchanged (with
# BRAIN_LAN_NARROW=0 it reads "admin-token").
# FAILURE:  {"user_id":"bob","via":"oidc"}           — the client chose its identity.

# 3. Underscore variant — nginx must drop the header name.
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X_Forwarded_Email: alice@example.org' \
     http://192.0.2.10:8769/api/v1/me

# 4. Skip-auth smuggling (§5.4).
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X-Forwarded-Uri: /sw.js' https://brain.example.org/api/v1/me
# expected: 302. A 200 is GHSA-7x63-xv5r-3p2x, exploitable right now.

# 5. The API must not be reachable without a token.
curl -s -o /dev/null -w '%{http_code}\n' http://192.0.2.10:8050/v1/me
# expected: 401 or 403 — and ideally connection refused, because the port
# should not be published at all (reverse-proxy.md §2).
```

Test 2 has a subtlety [`verify.sh`](../identity/verify.sh) is explicit
about: with `BRAIN_TRUST_IDENTITY_HEADER=0`, eri-brain-api never reads the header, so
a "correct" answer proves nothing about your proxy. The test is only meaningful
once identity is on.

An intermediate result worth recognising: **403 `nessun utente corrisponde`** on
test 2 means the header *is* being read from the client. The forgery failed only
because the address was not in the registry — with a valid address it would have
succeeded. Treat that as a bypass, not a pass
([`verify.sh`](../identity/verify.sh)).

### 6.3 Observing the header on the wire

Before depending on it, watch it arrive. Add a temporary `log_format` to the
dashboard's nginx that prints what came in next to what goes out
([`oauth2-proxy.md`](../identity/oauth2-proxy.md)):

```nginx
log_format ident '$remote_addr $server_port "$request" '
                 'fwd-email="$http_x_forwarded_email" -> "$brain_identity_email"';
access_log /var/log/nginx/access.log ident;
```

Restart the dashboard, load the site from an authenticated browser, read the
logs. On port 8770 you should see the provider's address on both sides; on 8769
the right-hand side must be empty no matter what the left-hand side says. That
one line is the entire design, visible.

---

## 7. What is not verified

- Written without a running deployment or a container runtime. **No command in
  this document was executed while writing it.** The measured outputs quoted in
  §5.4 are from [`oauth2-proxy.md`](../identity/oauth2-proxy.md), recorded
  against a test instance with that configuration.
- **Only Pocket ID has actually been run against this project.** The Authentik
  and Keycloak sections are derived from those products' documented OIDC
  behaviour plus the requirements this project imposes (§1, §4). Nobody has
  logged into an ERI install through either. Expect the issuer URL and the
  redirect-URI matching rules to be where they bite; use §6.3 to see what the
  provider actually sends before you flip `BRAIN_TRUST_IDENTITY_HEADER`.
- The compose fragment in §2 is illustrative. At the time of writing,
  [`README.md`](../../README.md) recorded that no publishable
  `docker-compose.yml` was in the repository. If one has since landed, **it is
  authoritative over this fragment** for service names, variable names and
  profiles — check it before copying anything here.
- The oauth2-proxy defaults in §2 are from the 7.7.x documentation as recorded
  in [`oauth2-proxy.md`](../identity/oauth2-proxy.md) — that document is
  explicit that it did not observe them on the wire
  ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). If you pin a newer
  version, re-read the flag table for that release.
- `v7.15.2` is named because it is the first release past the advisory range. No
  claim is made that it is the current release, or that it is free of other
  issues.

---

## 8. Sign-in from the apps and the CLI («Accedi con Pocket ID»)

The phone apps and `eri login` can sign in at the provider themselves and get
their device token without the dashboard's QR. Contract: SPEC §94; decision:
ADR 0007.

1. At the provider, create a **public** client (no secret): authorization code
   with PKCE S256 and the device code grant; redirect URIs
   `eri://oauth/callback/brain`, `eri://oauth/callback/chat`,
   `eri://oauth/callback/notes`, `eri://oauth/callback/tasks`,
   `eri://oauth/callback/finance`, `eri://oauth/callback/mail`; scopes
   `openid profile email`.
2. brain-assist: `ERI_APP_OIDC_CLIENT_ID=<that client>`. The issuer is
   `OIDC_ISSUER_URL`, people are mapped by `sub` with the same `OIDC_SUB_MAP`
   the MCP servers use. An unknown `sub` gets nothing.
3. Any other OIDC provider, or more than one: `ERI_AUTH_PROVIDERS` as a JSON
   list (id, name, icon, issuer, client_id, flows, `map`, `require_groups`).
   Mapping by e-mail is opt-in (`"map": {"claim": "email", "registry": true}`)
   and accepts only `email_verified: true`. Non-OIDC sign-in: a Python module in
   `ERI_AUTH_PLUGINS` (SPEC §94.5).

Check: `curl https://<assist>/v1/auth/providers` lists the provider with its
endpoints and no mapping.

The MCP OAuth front (`AUTH_MODE=oidc|oidc-direct`) now reads the provider's
endpoints from its discovery document, with `OIDC_AUTHORIZATION_ENDPOINT`,
`OIDC_TOKEN_ENDPOINT`, `OIDC_JWKS_URI` as overrides; Pocket ID's paths are only
the fallback.

With `AUTH_MODE=oidc` the front does not forward the RFC 8707 `resource`
parameter to the provider (Pocket ID v2 rejects it with `invalid_request`).
Set `OIDC_FORWARD_RESOURCE=1` only for a provider that supports RFC 8707.

---

## See also

- [`reverse-proxy.md`](reverse-proxy.md) — the edge, and the two-port model.
- [`backup-restore.md`](backup-restore.md) — the registry that all of this
  resolves against is in the database; losing it locks everyone out.
- [`../identity/oauth2-proxy.md`](../identity/oauth2-proxy.md) — flags, the
  advisory, the three ways to observe the header. Italian.
- [`../../packages/brain_core/auth/README.md`](../../packages/brain_core/auth/README.md)
  — credential precedence and the four credentials. Italian.
