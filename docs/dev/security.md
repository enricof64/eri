# Security and privacy rules

ERI holds the most private data a person has: documents, health,
money, mail, location, and family members' data. It serves several people from
one installation. These rules apply to every change, and they are what a
reviewer checks first. Report vulnerabilities privately through GitHub's
security advisory form, not in a public issue. The adversaries and the numbered claims these
rules protect are in [`docs/security/THREAT-MODEL.md`](../security/THREAT-MODEL.md).

## 1. Multi-user: act for the caller, and only the caller

- **Identity comes from authentication, never from input.**
  - In eri-brain-api and eri-rag-api: `brain_core.auth` (`Actor`), through
    `self_or_admin()`, `require_scope()` and `require_admin` in
    `packages/brain_core/auth/deps.py`.
  - In brain-assist: the `Principal`. Call `principal.ensure(uid)` before
    reading or writing someone's data.
  - In tool servers: `brain_core.broker.verify()`.

  A user id in a query parameter, a request body, a prompt or an unsigned
  header is not an identity.
- **Two checks, kept separate.**
  - `ensure_self_or_admin` covers *personal configuration*: my connectors, my
    tokens.
  - `ensure_scope` covers *data*: memories, documents, tasks.

  Reading is wider than writing. A `reader` grant lets one account read
  another, but never lets it write or delete there (`Principal.writable`).
  Grants are never transitive (SPEC §31).
- **Isolation by default.** Shared data exists only through an explicit scope
  (a household group) or `shared_with` on a connection.
- **Credentials per person.**
  - A tool uses the *caller's* connector (SPEC §31.3, §32). No
    installation-wide token may serve everybody.
  - No "primary user" shortcut in new code. Older paths that still have one
    are being removed.
  - An administrator may configure another person's modules only through the
    audited admin path (SPEC §32.6).
- **Tool servers** verify `X-Brain-Identity` (Ed25519, `aud` = their own base
  URL, short TTL) and fail closed. They receive `X-Brain-Connectors` only for
  connectors they declare **and** the operator trusts (`MCP_BROKER_TRUSTED`).
- **Tests** must include a second person who is refused, or who sees only
  their own data.

## 2. No hard-coded people, hosts or places

The project started as one person's system and is being generalised. Do not add
new specifics:

- **No hard-coded identities.** No real names, user ids, e-mail addresses or
  phone numbers in code, tests, fixtures, prompts, presets or docs. Use
  fictional names (`alice`, `bob`) and reserved examples (`example.org`,
  `*.example`, `*.test`, `192.0.2.0/24`, `+1 555 0100`).
- **No machine-specific values.** No hostnames, LAN IPs, personal domains or
  absolute host paths. Such values come from configuration: env vars,
  `.env.example`, Gradle properties, `/v1/me`.
- **No fixed place, language or time zone** baked into a tool. A home
  location, a language or a time zone is a setting with a neutral default.
- **No person-specific defaults.** Defaults such as `BRAIN_DEFAULT_USER` must
  not name a person in new code.

## 3. Secrets

- **Where secrets live.**
  - Env vars or `*_FILE` mounts (Docker secrets), documented in
    `.env.example`.
  - Never in code, compose defaults, URLs (query strings end up in access
    logs), or the repo.
  - Never in the browser: nginx injects server-side tokens.
- **Compare tokens** with `hmac.compare_digest`.
- **Store hashes.** MCP/app tokens (`sbmcp_…`) are shown once and stored only
  as SHA-256.
- **Encrypt at rest.**
  - Connector secrets use AES-256-GCM with associated data
    `(owner, row, field)` and `CONNECTOR_KEY_FILE`;
    `python -m brain_core.connector_crypto genkey|status|migrate|rotate`.
  - MCP server auth secrets use `MCP_SECRET_KEY_FILE`.
  - Per-person sensitive stores, such as health, use a master key file.
- **Logs.**
  - No tokens, passwords, broker headers, connector bundles or message bodies.
  - No `print`.
  - brain-assist's `toollog` drops argument values whose key looks secret.
    Keep your argument names honest (`password`, `token`).
  - Services that receive sensitive data in query strings disable access logs
    (health-agent runs uvicorn with `--no-access-log`).
- **gitleaks** scans the full history of every PR. A leaked secret must be
  **rotated**. Deleting the commit is not enough: it stays reachable on
  GitHub.

## 4. SSRF

Any URL that comes from a person, a connector config, a document or a remote
API is untrusted. These services run inside the Docker network, next to
databases and admin interfaces.

- **brain-assist → tool servers**: `brain-assist/assist/mcp_client/netguard.py`.
  - Only `http`/`https`, with no userinfo.
  - The host is resolved once, and every address must be public unless it is
    in `MCP_ALLOWED_NETWORKS` or `MCP_ALLOWED_HOSTS`.
  - The connection goes to the vetted IP, which defeats DNS rebinding.
  - Cloud metadata addresses are always blocked.
  - Redirects are never followed.
  - The `servers` field of a remote OpenAPI document is ignored.
- **Tool server → its upstream**: accept a connector URL only if it equals the
  configured base URL or one of `*_ALLOWED_URLS` (`allowed_wf()` in
  `integrations/portfolio-tracker/server/finance_agent/identity.py`). Otherwise return 400. A
  connector must not turn your server into a proxy.
- **Fetching arbitrary web URLs**: resolve the host and require
  `is_global and not is_multicast` for every address, after unwrapping
  IPv4-mapped IPv6. Allow ports 80 and 443 only, require a dotted host, and do
  not follow redirects blindly (`integrations/mealie/server/chef_agent/video.py`, `check_url`).
- **Connection tests** ("Test" buttons) must refuse loopback, link-local,
  unspecified and multicast targets (`packages/brain_core/connectors/email.py`,
  `_host_ok`).

## 5. Write operations and approvals

Nothing that changes the world runs on the model's word alone.

| Path | Mechanism |
|---|---|
| Built-in writes (calendar, mail, uploads, therapy plans) | Two steps. The first call returns a **draft** and a `confirm_id`, and the app shows a Yes/No card. The second call is accepted only in a later turn whose user text is a confirmation (`assist/tools/agenda.py`). |
| MCP/OpenAPI tools | Every non-GET (or non-`readOnlyHint`) tool is a write and creates a **phone approval**: nonce, 120 s TTL, an approver token only (`assist/approvals.py`). The exception is a tool the owner marked `trusted`. Without an approver configured, untrusted writes are not offered at all. |
| Server operations (`azione_server`) | A phone approval that signs an HMAC token for the operations broker |
| Inside a tool server | Your own preview/`conferma` gate for consequential writes (`health_agent/app.py` `_gate`) |

**A "yes" typed in chat never approves an approval.** Do not add
auto-approval, "always trust" defaults or bypass flags. Mark a tool `trusted`
only when it is harmless, or when it is a POST that writes nothing.

## How REST auth is enforced

`eri-brain-api` and `eri-rag-api` install one global middleware, `rest_auth.install(app, ...)`
(`shared/rest_auth.py`). Every request needs a valid bearer token whose scope covers the route; there is no
per-route decorator to forget. The mode comes from `REST_AUTH_MODE` and **defaults to `enforce`** (unset or
empty means `enforce`; `log` and `off` exist for migrations and must be written explicitly; a non-enforcing
mode logs a warning at start-up). In `enforce` a missing, invalid or out-of-scope token is a 401/403, and
a failed lookup fails closed. The only public paths are `/health` plus what the service passes as
`public_paths`: `/v1/about` on both, and on `eri-brain-api` also `/v1/mcp-tokens/verify`, `/health/deep` and
`/metrics`. `/docs` and `/openapi.json` are public only when `ERI_API_DOCS=1`. CORS preflight (`OPTIONS`)
is let through. `tests/test_rest_auth_default.py` pins the default to `enforce`.

## 6. Data minimisation

- **Model context.** Send the model only what the turn needs. Tool results
  are clipped and labelled as data, not instructions:
  `[<server> · <tool>]`.
- **Health data** is excluded from end-of-conversation memory
  (`memory_end.py`, `SENSITIVE_TOOLS_DEFAULT`) and from notifications on the
  lock screen.
- **Attachments and images** stay in memory and are not logged.
- **Personal data in the repo.** Never commit live datadirs, exports, `.env`,
  keystores, or fixtures copied from real data. Read `.gitignore` before you
  add a path.
