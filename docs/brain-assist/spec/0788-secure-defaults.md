## 788. Secure defaults when exposed (2026-11-30, branch `track/secure-defaults`)

ERI was built on the assumption «everything sits behind a VPN or the LAN». Once
the project is public, anyone can install it and put it on the Internet, so the
defaults must hold without that assumption. This section lists what changed, the
variables it adds, and what is deliberately NOT done. The operator's guide is
[`docs/operate/hardening.md`](../../operate/hardening.md).

An installation that already has explicit values in its `.env` keeps them: every
change below is either additive, a log line, or switched back with one variable.

### 788.1 Contract

**API docs off.** `/docs`, `/redoc` and `/openapi.json` of `mem0-api`,
`eri-rag-api`, `brain-assist` and `code-runner` answer 404 unless `ERI_API_DOCS=1`
(`.env`; the compose file passes it to the three services that do not read the
whole `.env`). Before, `shared/rest_auth.py` kept `/docs` and `/openapi.json`
public even in `enforce`. Not changed on purpose: the tool servers (`chef`, `finance`,
`health`, `integrations/broker-example`) keep their own `/openapi.json`, which
brain-assist reads to build their tools (`mcp_client/openapi.py`); they already
had `docs_url=None`.

**Security headers.** Every HTTP response of `mem0-api`, `eri-rag-api` and
`brain-assist` carries `X-Content-Type-Options: nosniff` and
`Referrer-Policy: no-referrer` unless the route set its own. A pure ASGI
middleware (SSE and WebSockets untouched; added outermost so the 401 of
`rest_auth` has them too). Not added on purpose: `X-Frame-Options` (artifacts
render in frames) and `Cross-Origin-Resource-Policy` (signed attachment URLs are
read by native players and WebViews).

**`GET /v1/about` of mem0-api** (a public route) returns `owner_users: []` to a
caller that presented no credential. The anonymous `lan` actor that
`REST_AUTH_MODE=log` produces does not count as a credential. With a token, an
OIDC identity or the admin token the list is as before.

**Start-up warnings** (logs only, nothing refuses to start):
`rest_auth.install` warns when `REST_AUTH_MODE` is not `enforce`;
brain-assist and the dashboard container warn when the publish spec of their
port is not loopback. A process in a container cannot see the host's bind
address, so the compose file hands it over: `ERI_PUBLISHED` =
`${SB_BRAIN_ASSIST_PORT:-127.0.0.1:8790}` and `${SB_DASHBOARD_PORT:-127.0.0.1:8769}`.
A compose file that does not set it (another deployment) stays silent.
`code-hostd` prints a warning to stderr when it starts.

**Installer.** `install/lib.sh: weak_secret / check_weak_secrets`:
`./install.sh` refuses to continue when `POSTGRES_PASSWORD`, `BRAIN_ADMIN_TOKEN`,
`BRAIN_REST_TOKEN`, `ASSIST_PROXY_SECRET` or `ASSIST_INTERNAL_TOKEN` in `.env`
is an example or weak (shorter than 16 characters, one repeated character, or a
placeholder such as `changeme`, `password`, `example`, `your-…`). The message
says how to fix it and what each rotation needs. A weak `POSTGRES_PASSWORD` of a
database that already exists is a warning with the `ALTER ROLE` steps, because
editing `.env` alone would lock mem0-api out. `ERI_ALLOW_WEAK_SECRETS=1`
downgrades the refusal to a warning (throw-away stacks). mem0-api does not
refuse to start on weak secrets: that would break running installations.
`--lan` together with `--no-harden` exits with status 2; `--lan` with REST auth
not `enforce` at the end of the run fails (status 1).

**`install/check_exposure.py`** (standard library, no Docker, no network) reads
`.env` and reports published ports beyond loopback, `REST_AUTH_MODE != enforce`,
`ASSIST_LAN_IDENTITY` with an open dashboard, `CORS_ORIGINS=*`, the `code-host`
profile and `ERI_API_DOCS=1`. `install.sh` prints it at the end (informational);
`--strict` makes findings an exit status 1.

### 788.2 Decided NOT to change (and why)

- The dashboard port 8769 stays a no-login admin door on loopback by design
  (emergency access when OIDC is down); no login was added to it.
- `code-hostd` is already opt-in (overlay file + profile `code-host`); no extra
  acknowledgement variable was added, because a service that refuses to start
  would break installations that run it today.

### 788.3 Second phase

The three decisions left open above, taken on 2026-12-01:

- **`REST_AUTH_MODE` defaults to `enforce`** in `shared/rest_auth.py` and in the compose
  file (unset or empty = `enforce`; an explicit value, `log` included, wins and is never
  rewritten). Because `enforce` needs the stack's own bearer to be a registered token,
  mem0-api registers `BRAIN_REST_TOKEN` at start-up (`tokens.register_service_token`): only when
  the mode is `enforce`; row `internal-services`, scope `all`, no expiry, only the SHA-256; a
  row with the same hash or the same name is left alone (the latter is reported); a database
  error never stops the API. It logs a WARNING saying the default changed.
- **Profile `auth`:** `OIDC_EMAIL_DOMAINS` has no `*` default (unset = `unset.invalid`: nobody
  signs in; `${VAR:?}` is not used because compose evaluates it for every profile);
  `OIDC_REQUIRE_VERIFIED_EMAIL` defaults to `1` in the code and in the compose file
  (only an explicit `email_verified: false` is refused).
- **Ports 4180, 8777, 8778** bind `127.0.0.1` in the repo's compose file
  (`SB_AUTH_PORT` & co. now hold `ip:port`). A deployment with its own compose file is untouched.
  `install/check_exposure.py` knows them and the `auth` profile values.

### 788.4 Tests and what is verified

`tests/test_secure_defaults.py` (weak secrets through `bash -c` on `install/lib.sh`,
`--lan --no-harden`, exposure check, docs off and headers on a real `rest_auth`
app, the 401 included, the startup warning, compose wiring, hostd and the Docker
socket opt-in); `mem0-api/tests/test_secure_defaults.py` (docs off, `/v1/about`,
headers); `brain-assist/tests/test_secure_defaults.py` (docs off, headers not
overwriting a route's own, publish-spec warning). All in-process, no network.
