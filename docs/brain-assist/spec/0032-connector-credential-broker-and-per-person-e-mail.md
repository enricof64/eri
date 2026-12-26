## 32. Connector credential broker and per-person e-mail (2026-10-11, branch `feat/user-connectors-email`)

ERI is the hub: every agent (ERI Chef, a media agent, a future e-mail manager, an MCP
server…) works on **the caller's own accounts**, linked once in *Settings → Connected modules*
and never configured per agent. brain-assist is the broker; this section is the contract.
It generalises §30.6 (old PR 115) and stays backward compatible with it.

### 32.1 What a tool server receives (OpenAPI and MCP alike)

| Header | When | Content |
|---|---|---|
| `X-Brain-User` | identity sent | caller's user id (unsigned, informational; old PR 115 servers read it) |
| `X-Brain-Identity` | identity sent | compact JWS, `alg: EdDSA` (Ed25519), `typ: sb-broker+jwt`, `kid`; claims `iss: "second-brain"`, `sub` (user), `aud` (the server's base URL as registered, no trailing slash), `iat`, `exp` (= `iat` + `MCP_BROKER_TTL_S`, default 120 s, max 900), `jti`, `conns` (connectors whose credentials travel with this call), `cred` (base64url SHA-256 of the `X-Brain-Connectors` value, when present) |
| `X-Brain-Connectors` | trusted server, caller has ≥ 1 of its connectors | base64url(JSON `{connector: config}`): the caller's OWN configuration of each connector, all fields, secrets in clear; a multi-account connector (`email`) as `{"instances": {id: config}}` with the *resolved* config (provider presets applied, §32.4). A connector the caller has not linked is absent — which operation needs which service is the server's business |
| `X-Connector-Token` / `X-Connector-Url` | old PR 115 single-connector rule (`mealie=http://chef-agent:8000`) | unchanged: the caller's token/url; caller without it → tool error, server not called, no approval asked |

- Public keys: `GET /v1/broker/jwks` on brain-assist (no auth; JWKS with one OKP/Ed25519 key).
  The private key is `MCP_BROKER_KEY_FILE` or `broker_ed25519.pem` next to `MCP_STORE`, created
  0600 on first use (keep it in the persistent volume; rotating = deleting it, servers refetch on
  an unknown `kid`).
- Per call, also after a phone approval (as the person who asked, §30.6). MCP: per-call headers,
  and one MCP session per (server, caller) — a session opened with somebody's identity is never
  reused for somebody else.
- All names above are reserved: an OpenAPI operation cannot declare them as model-filled
  parameters, a stored auth header cannot use them, and the broker's values override anything.
  They are never logged.

### 32.2 Which servers get what: the declaration narrows, the operator grants

- **Declaration** (by the server): OpenAPI `"x-second-brain": {"connectors": ["email"]}` at the
  document root; MCP the same object in `capabilities.experimental["second-brain"]` of the
  `initialize` result. Read at discovery, stored in `server_info.broker` (≤ 12 connector keys).
- **Trust** (by the operator, brain-assist env): `MCP_BROKER_TRUSTED=<base URL>,...` → the server
  gets whatever it declares; `MCP_USER_CONNECTORS=<a>+<b>=<base URL>` → it gets at most `a`, `b`
  (§30.6 syntax, `+` for several). Match = same origin, path prefix by segments.
- **Effective** = declared ∩ granted (granted alone when the server declares nothing).
- **Identity** (`MCP_BROKER_IDENTITY`): `all` (default) → every registered server, including those
  that declare nothing, gets `X-Brain-User` + `X-Brain-Identity` and nothing else; `trusted` →
  only trusted servers (the pre-§32 behaviour for the others); `off`.
- Why trust stays with the operator: a server URL that any member can register must never collect
  other people's secrets (§30.6). The signed identity is safe to send anywhere: `aud` binds it to
  one server and it expires in two minutes.

### 32.3 Verifying (tool server side)

`packages/brain_core/broker.py` (stdlib + `cryptography`): `verify(request.headers,
audience=<my base URL>, keys=Jwks("http://brain-assist:8000/v1/broker/jwks"),
replay=ReplayGuard())` → `Caller(user, connectors)`, `caller.connector("mealie")`,
`caller.instances("email")`; raises `BrokerError(code)`: `broker.missing|malformed|alg|kid|
signature|issuer|audience|expired|lifetime|user_mismatch|cred_mismatch|bundle|replay`. Checks the
signature, issuer, audience, lifetime (30 s leeway), `X-Brain-User == sub`, and that the
credentials header is exactly the signed one and only holds signed connectors. Minimal example
server: `integrations/broker-example/server.py` (declares `email`, `whoami` + `mailboxes`).
Servers built for ERI (chef-agent, media agent, e-mail manager) SHOULD verify the identity;
chef-agent verifies the identity too since 2026-12 (V3-C1: the person comes only from the signed token; the
§30.6 token headers still carry the Mealie token, which is itself the authority over Mealie).

### 32.4 Per-person e-mail

- **Connector** `email` (`packages/brain_core/connectors/email.py`): per-user and **multi-account**
  (`multi: true`, ≤ 10 per person, `exclusive: ["default"]`). Fields: label, address*, app
  password* (secret), login (default = address), sender name, IMAP/SMTP host+port, sent folder,
  default sender. Presets for Gmail, iCloud, Yahoo, Fastmail (address + app password suffice).
  Never plain text: 993/465 implicit TLS, 143/587 STARTTLS; other ports refused
  (`MAIL_EXTRA_IMAP_PORTS`/`_SMTP_PORTS` to allow more). OAuth: not supported yet.
- **Storage**: one `brain_user_services` row per account, key `email:<id>` (generic for any
  `multi` connector). Secrets are masked on every read (like every connector; at rest they are
  in the registry's JSONB like the others — no new storage).
- **API (mem0-api)**, self or admin (403 otherwise; `norm_user` clamps to the actor):
  `GET /v1/users/<u>/services/<svc>/instances`, `PATCH …/instances/<id>` (create/merge; empty
  string removes a key; setting `default` true clears it on the others; 422 bad id/port/address,
  `connector.too_many`), `DELETE …/instances/<id>`, `POST …/instances/<id>/test` (the connector's
  protocol-native `check()`: IMAP login + SMTP login, then logout; no message read or sent;
  answers only `{ok, reason, imap, smtp}` — never server text or secrets; loopback/link-local
  targets refused). `GET /v1/users/<u>/services` shows multi connectors as
  `{multi, instances: {id: {config (masked), missing}}}`. `GET /v1/internal/connections/email`
  (service token only): `{multi: true, users: {u: {instances: {id: resolved config}}}}`.
- **Dashboard**: *Moduli collegati* renders `multi` connectors as a list of accounts (add with a
  short id, edit, Test, delete). The Android app has no connector editor (unchanged).
- **brain-assist mail tools** (`mail_accounts|search|read|triage|send`, `assist/mailboxes.py`):
  always the CALLER's mailboxes — their `email` accounts plus, only for the legacy owner
  (`MAIL_LEGACY_OWNER`, else first of `MAIL_OWNERS`, else the primary user), the deployment's
  himalaya config (P9, §9). Naming another person's mailbox = "not configured". Offered to the
  legacy owner and to whoever has linked a mailbox (60 s cache); never in shared conversations,
  the couple group or the secretary. Connector mailboxes run through himalaya with a generated
  per-person TOML (0600 in `MAIL_RUNTIME_DIR`, 0700; **no secret in it**: `auth.cmd = "printenv
  SB_MAIL_PW_<n>"`, the password passed only to that child process, which never inherits the
  deployment's `MAIL_*`). Sending keeps §9.3 (explicit order + confirmation next turn); the
  assistant mailbox exemption applies only to the legacy `MAIL_AUTOREPLY_ACCOUNT`, never to a
  person's mailbox with the same name. `account` empty in `mail_send` = the default sender.
- **Agents**: a mail-organising agent declares `{"connectors": ["email"]}`, is trusted with
  `MCP_BROKER_TRUSTED`, and receives the caller's mailboxes per call (§32.1).

### 32.5 Deploy (no data migration needed)

1. Redeploy mem0-api (catalog + routes), brain-assist, dashboard. Nothing changes for the legacy
   owner: the himalaya config keeps working as before for them only.
2. Optional, to move the legacy mailboxes to the owner's connectors: in *Moduli collegati → Email*
   add each mailbox (same short name as in `config.toml`, e.g. `work`, `gmail`) with its app
   password; a connector mailbox wins over the legacy one with the same name. Keep the
   assistant's own mailbox (`MAIL_AUTOREPLY_ACCOUNT`, auto-reply job) in the himalaya config.
3. Agents: set `MCP_BROKER_TRUSTED=<agent base URL>` for servers that should receive credentials;
   persist the broker key (default `/data/broker_ed25519.pem`).

Tests: `packages/brain_core/test_broker.py`, `packages/brain_core/connectors/test_email.py`,
`mem0-api/tests/test_user_connectors.py`, `brain-assist/tests/test_broker.py`,
`brain-assist/tests/test_mail_connectors.py`, `brain-assist/tests/test_openapi_userconn.py`.

### 32.6 Administrators configure another person, with an audit trail (branch `feat/admin-manage-user`)

> **Amended by §311.1:** this no longer applies to e-mail mailboxes. An administrator cannot create, edit, replace the secret of or test a member's mailbox (403 `mail.owner_only`); they keep read of non-secret metadata and removal (audited). Every other connector is unchanged.

- **Who**: an administrator (`is_admin`) may read and change another person's connected modules
  (`/v1/users/<u>/services[/<svc>[/instances/<id>]]`, tests included), profile (`PATCH
  /v1/users/<u>`), visibility grants. Everybody else only their own: enforced by mem0-api
  (`self_or_admin`, `admin_only`, `norm_user`), not by the UI.
- **Audit** (`brain_admin_audit`, created on first use): one row per action taken on a user
  OTHER than the actor — `actor`, `via`, `target`, `action` (`view`, `service.update|replace|
  unlink|test`, `instance.update|delete|test`, `user.create|update|deactivate`,
  `grant.add|revoke`), `detail` with key/field NAMES only (never values, never secrets). Reads
  (`view`) at most once per 10 min per (actor, target, page). Grants are recorded on both sides
  (subject and object). An audit failure never undoes the change (logged).
- **API**: `GET /v1/users/<u>/audit` (self or admin) — what administrators did on that profile;
  `GET /v1/admin/audit?target=&actor=` (admin only).
- **Dashboard**: tab *Gestisci utenti* (next to *Accessi*): pick a person → their connected
  modules with the banner «Stai configurando come: <name>» and that person's log. The banner
  appears wherever an administrator edits somebody else's modules. Non-administrators see, in the
  tab and in *Impostazioni → Collegamenti*, «Modifiche fatte da un amministratore sul tuo profilo».
- Tests: `mem0-api/tests/test_admin_audit.py`.

### 32.7 Tools that do not need the connector (2026-10-12, branch `feat/chef-video`)

A server under a old PR 115 single-connector rule refuses, inside brain-assist, every call of a person
without that connector (§30.6). Some of its tools may need only WHO is calling (ERI Chef's
cooking manual, calculator, video reader). A tool declares it:

- OpenAPI: `"x-second-brain": {"connector": "optional"}` on the **operation**; MCP: the same
  object in the tool's `_meta["second-brain"]`. Read at discovery (`registry.clean_tool` →
  `connector: "optional"` in `tools_cache`), never from the call's arguments.
- Effect (`broker.headers_for(..., connector_optional=True)`): a caller without the connector, or
  with the connector registry unreachable, is called with the identity only — `X-Brain-User`
  (sent whatever `MCP_BROKER_IDENTITY` says: the tool asked for the person) and, per the policy,
  `X-Brain-Identity` with `conns: []`. A caller WITH the connector still gets their credentials
  (one code path on the server). Approval rules are unchanged (a write still asks unless
  trusted).
- Safe by construction: the declaration can only make brain-assist send LESS; it never widens
  what the operator granted. An invalid user id still fails before any call.
- Tests: `brain-assist/tests/test_openapi_userconn.py` (`tips`/`calc` operations of the echo
  server), `brain-assist/tests/test_chef_agent.py` (chef's marked operations),
  `integrations/mealie/server/tests/test_identity.py`.

