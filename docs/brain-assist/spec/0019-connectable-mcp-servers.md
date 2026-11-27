## 19. Connectable MCP servers (2026-10-07, branch `feat/p10-mcp-schedules`)

Section number chosen to avoid the parallel P10 branches (§17 agents, §18 artifacts).
A person connects remote MCP servers; their tools become available to ERI and to the
custom agents (§17) that allow them. Code: `assist/mcp_client/` (`protocol.py`,
`netguard.py`, `crypto.py`, `store.py`, `registry.py`, `routes.py`); tests
`tests/test_mcp.py` against a real MCP server on 127.0.0.1 (`tests/fake_mcp.py`).

### 19.1 Model
| Field | |
|---|---|
| `owner` | the creator, or a shared account it belongs to (members see it read-only) |
| `slug` (unique, `[a-z0-9-]{1,24}`), `name` | the slug is the `<server>` of the tool names |
| `url`, `transport` | `auto` (streamable HTTP, falling back to legacy HTTP+SSE on a 4xx to the first POST), `streamable_http`, `sse`. **No stdio**: it would run commands in the container |
| `auth` | `{header (default Authorization), value}` — value encrypted at rest, **write-only** (the API returns `{header, configured}`) |
| `enabled`, `offer_to_eri` | `offer_to_eri: false` = agent-only server |
| `tool_allow`, `tool_deny` | glob lists on tool names (empty allow = all) |
| `tool_settings` | per tool `{enabled?, risk?: read\|write, trusted?}` |
| `timeout_s` | 2…120 (default 15) |
| cached | `tools_cache` (sanitised), `tools_fetched_at`, `server_info`, `detected_transport`, `last_error`, `last_ok_at` |

SQLite `MCP_STORE` (default `/data/mcp.sqlite`).

### 19.2 API (`/v1/mcp`, Bearer or the dashboard proxy; nginx forwards `mcp|mcp/.*`)
| Method and path | |
|---|---|
| `GET /v1/mcp` | `{enabled, can_manage, approvals_available, encryption_available, max_servers, transports}` |
| `GET /v1/mcp/servers` · `POST` | list (own + shared accounts'), create (201; `owner?`) |
| `GET` · `PATCH` · `DELETE /v1/mcp/servers/{id}` | `PATCH auth: null` removes the secret; `auth: {header}` without `value` keeps it; changing the URL to **another origin** with a stored secret requires re-entering it (422 `mcp.auth_required`) |
| `GET /v1/mcp/servers/{id}/tools?refresh=` | `{tools: [{name, title, description, exposed_name, selector, risk, risk_source, trusted, enabled, needs_approval, available, reason, annotations, input_schema}], fetched_at, error, approvals_available}`; `reason`: `not_in_allowlist`, `denied`, `disabled`, `approvals_unavailable` |
| `PATCH /v1/mcp/servers/{id}/tools/{tool}` | `{enabled?, risk?, trusted?}` (`null` resets to the default) |
| `POST /v1/mcp/servers/{id}/test` | discovery now: `{ok, ms, transport, protocol_version, server_info, tools_count}` or `{ok: false, error{code, message}}` |
| `POST /v1/mcp/test` | same for an unsaved `{url, transport, auth, timeout_s}` (nothing stored) |
| `GET /v1/mcp/catalog` | selectable tools for agent allowlists: `{selector: "mcp:<slug>:<tool>", exposed_name, server, tool, risk, needs_approval, available}` |

Management (create/patch/delete/test/refresh) only for `MCP_OWNERS` (default `MAIL_OWNERS`),
never with an `all` token: 403 `mcp.forbidden`. Others: 404 `mcp.not_found` for servers they
cannot see. Errors: 422 `mcp.url_blocked` / `mcp.no_key` / `mcp.slug` / `mcp.auth_header`,
409 `mcp.slug_taken` / `mcp.too_many`.

### 19.3 Security model
- **SSRF guard** (`netguard.py`): `http`/`https` only, no credentials in the URL; the host is
  resolved once and **every** address must be public unless in `MCP_ALLOWED_NETWORKS` (CIDR)
  or the host is in `MCP_ALLOWED_HOSTS`; cloud-metadata addresses are refused even inside an
  allowlisted network; the connection goes to the **vetted IP** (Host header and TLS SNI keep
  the name — no DNS rebinding); no redirects; no proxy from the environment; a legacy SSE
  `endpoint` must be same-origin. Checked on save and on every connection.
- **`read_url` uses the same guard without the allowlist** (`netguard.vet(url, allowlist=False)`,
  harness review 2026-10-13): only public addresses (no RFC 1918, loopback, link-local, CGNAT
  `100.64.0.0/10` incl. Tailscale, IPv6 ULA/link-local, NAT64 or IPv4-mapped forms of those),
  connection pinned to the vetted IP, at most 4 redirects each re-vetted, body streamed and cut
  at 2 MB, one 15 s deadline for the whole fetch. Firecrawl (deep research) follows redirects
  itself: the deployed Firecrawl must enforce public destinations too (§29).
- **Secrets**: Fernet with `MCP_SECRET_KEY(_FILE)`; without a key, servers with a secret
  cannot be saved. Never returned, never logged.
- **Untrusted content**: names, descriptions and schemas from a server are sanitised
  (known JSON-Schema keywords only, no `$ref`/vendor keys, bounded depth/width, capped strings,
  total size `MCP_SCHEMA_MAX_CHARS` — descriptions dropped first, then a permissive schema);
  results are text only (images/audio replaced by a marker), truncated to
  `MCP_RESULT_MAX_CHARS`, prefixed `[server · tool]`; responses capped at
  `MCP_MAX_RESPONSE_BYTES`; per-server timeouts.
- **Risk**: `read` when the server annotates `readOnlyHint: true`, otherwise `write`; the owner
  can override per tool. A **write tool never runs unattended**: the call creates an approval
  of kind `mcp` in the §15 store (same nonce, phone notification «Approve/Deny», limits,
  single use, 404 for others) with the arguments **frozen** in the request; on approval the
  frozen call runs and the outcome arrives as an `approval_result` notification and as a note
  in the conversation. The owner can mark a write tool `trusted` (runs directly). With no
  `OPS_APPROVER_TOKENS`, untrusted write tools are not offered at all.
- Approvals of kind `mcp` are decided by an app token of the person who asked
  (`OPS_APPROVER_TOKENS`, never `all`); `OPS_OWNERS` and the broker key are needed only for
  the server actions of §15. `GET /v1/app/approvals` items carry `kind` (`ops` | `mcp`).
- Channel profiles (secretary, WhatsApp roles…) pass a closed tool list: MCP tools are
  offered there only if the list names them (`mcp:<slug>:<tool>`, `mcp:<slug>:*`,
  `mcp__<slug>__*`). Background tasks (`delegate_task`) do not get MCP tools.

### 19.4 Tools in a turn and prompt cache
Tools are `mcp__<slug>__<tool>` (invalid characters → `_`, ≤ 64 chars), described as
`[<server name>] <description>` (+ "needs the owner's approval" for write tools). They are
read from the store (never waiting on the network; a list older than `MCP_TOOLS_TTL_S` is
refreshed in the background) and appended **after every built-in and device tool**, ordered by
slug then tool name, at most `MCP_MAX_TOOLS` (40).

**Cache impact**: Qwen renders `# Tools` before the system prompt. Appending MCP tools last
keeps the prefix up to them identical; the block is stable per user and changes only when a
server/tool/setting changes or a refresh discovers a different list — each change costs ONE
cold prefill of the MCP part + system prompt + history (~1–3k tokens, ~1–3 s), then it is
cached again. Users without MCP servers are unaffected (byte-identical block). Each MCP tool
costs its schema in every prompt (≈ 60–300 tokens): keep servers' allowlists tight.
Custom agents (§17.3 keeps the role's block and enforces the allowlist at execution; with `AGENT_TOOLS_MODE=scoped`, §692, only the tools the list names are declared): an
agent's allowlist adds the tools of **agent-only** servers it names (`tools_for(p, allowed,
agent=…)`), so only agents that use agent-only servers get a prefix of their own.

**With §17 agents**: `start_turn` passes the agent's `tools` to `mcp_tools_for`;
`GET /v1/agents/tools` lists the available MCP tools (`kind: "mcp"`, by exposed name) so the
agent editor can pick them; an agent allowlist names them by exposed name or glob
(`mcp__<slug>__*`), which `AgentTurn.allows` already matches. (`mcp:<slug>:<tool>` selectors
are accepted by channel profiles and scheduled runs, not by the agents' validator.)
The agent's «Tools enabled for this agent» line in the user message lists the offered MCP /
OpenAPI tools it allows as well (until 2026-10-07 it listed only built-in tools, so the model
was told not to call the external ones and answered that they were unavailable).

### 19.5 UI
(Web: now the Agent Studio's «Sorgenti di strumenti», §19.8.)
Dashboard Chat tab and the Android chat app: «Strumenti MCP» (add with test-before-save,
list with enable switch and last error, per-server test, tools with enable / risk / trusted,
delete; read-only for non-owners; warnings when approvals or encryption are unavailable).

### 19.6 Configuration
| Variable | Default | |
|---|---|---|
| `MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE` | — | Fernet key or ≥ 32-char passphrase; required to store secrets |
| `MCP_ALLOWED_NETWORKS` / `MCP_ALLOWED_HOSTS` | — | private ranges / hosts allowed (e.g. the Docker network and the LAN) |
| `MCP_OWNERS` | `MAIL_OWNERS` | who manages servers |
| `MCP_ENABLED` | `1` | |
| `MCP_STORE` | `/data/mcp.sqlite` | |
| `MCP_TOOLS_TTL_S` · `MCP_MAX_TOOLS` · `MCP_MAX_TOOLS_PER_SERVER` · `MCP_MAX_SERVERS` | 3600 · 40 · 100 · 20 | |
| `MCP_RESULT_MAX_CHARS` · `MCP_SCHEMA_MAX_CHARS` · `MCP_DESCRIPTION_MAX_CHARS` | 4000 · 4000 · 500 | |
| `MCP_MAX_RESPONSE_BYTES` · `MCP_SESSION_TTL_S` | 2000000 · 600 | |

### 19.7 OpenAPI tool servers (2026-10-07, branch `feat/openapi-tool-servers`)
Additive: the same registry also holds **OpenAPI tool servers** (`type: openapi`), the HTTP
APIs Open WebUI calls "tool servers". Same API, store, UI, owners, encryption, SSRF guard,
sanitising, ordering/cache rules and phone approvals as above; only discovery and calls differ.
Code: `assist/mcp_client/openapi.py`; tests `tests/test_openapi.py` against a real FastAPI app
on 127.0.0.1 (`tests/fake_openapi.py`).

- **Model**: two new columns, added in place on an existing store: `kind` (`mcp` default |
  `openapi`, exposed as `type`) and `spec_url` (OpenAPI only; empty = `<url>/openapi.json`; a
  relative path is resolved against `url`). `url` is the **base URL** of the API: the
  document's `servers` are ignored. `transport` does not apply. The type of a saved server
  cannot change (422 `mcp.type_fixed`: its tool names would).
- **API**: `POST /v1/mcp/servers` and `POST /v1/mcp/test` accept `type` and `spec_url`;
  `PATCH` accepts `spec_url`; servers carry `type` and the effective `spec_url`; tools carry
  `kind` and, for OpenAPI, `method` and `path`; `GET /v1/mcp` adds `types`; the catalog adds
  `type`. The document URL is vetted like the base URL (422 `mcp.url_blocked`).
- **Discovery**: one GET of the document (JSON only, OpenAPI 3.x or Swagger 2.0, size-capped
  like MCP responses). Each operation (`get`/`head`/`post`/`put`/`patch`/`delete`) becomes a
  tool named after its `operationId` (otherwise `<method>_<path>`; duplicates get `_2`…),
  described by `summary` + `description`. Arguments: path/query/header parameters plus the
  JSON request body as one flat object; a body that is not an object or collides with a
  parameter goes under one `body` argument. Local `$ref`s are inlined (bounded; cycles cut),
  then the schema goes through the same sanitiser. Operations that cannot be called (required
  non-JSON body, required cookie parameter, reserved header) are skipped.
- **Names and selectors**: `oapi__<slug>__<operation>`; selectors `oapi:<slug>:<op>`,
  `oapi:<slug>:*`, `oapi:*`, or the exposed name/glob (`oapi__<slug>__*`). Selectors never cross
  kinds: `mcp:*` does not select OpenAPI tools. `GET /v1/agents/tools` lists them with
  `kind: "mcp"` (external tool) and `protocol: "openapi"`.
- **Risk**: GET/HEAD = `read` (`risk_source: method`), every other method = `write` → phone
  approval (kind `mcp`, frozen arguments) unless the owner marks it `trusted`; the owner can
  override per operation as for MCP tools. The propose/preview step of a two-step action is
  `read` whatever its method (`risk_source: preview`, §45.1).
- **Calls**: `<base url><path>` with path parameters percent-encoded (`.`/`..` refused), query
  parameters (lists repeated), JSON body, the stored auth header; vetted and pinned like MCP
  connections, no redirects, the same timeout. JSON answers are compacted, then truncated to
  `MCP_RESULT_MAX_CHARS`; an HTTP error ≥ 400 is returned to the model as a tool error with the
  first 1500 characters of the body (so a 422 can be corrected); 401/403 → `openapi.http_<code>`.
  The auth header is sent to the document URL only when it has the same origin as `url`.
- **UI**: the «Strumenti» add form of the dashboard chat and of ERI Chat has a type selector
  (MCP | OpenAPI); OpenAPI shows the document URL instead of the transport.

### 19.8 Tool sources in the Agent Studio (2026-10-13, branch `feat/mcp-section`)
On the web the MCP/OpenAPI servers moved from the «Strumenti MCP» dialog to the Agent
Studio's **«Sorgenti di strumenti»** (§17.7); the account menu entry opens it. Same API,
same rules (owners in `MCP_OWNERS` manage, the others read; SSRF guard; secrets
encrypted, write-only; write tools behind the phone approval unless trusted).

- **List**: one card per server with type, state (`collegata` · `errore` · `spenta` ·
  `in collegamento` · `nessuno strumento`), tools available/total, offered to ERI or
  agents only, how many of the person's agents use it, last error.
- **Detail**: test, refresh tools, enable, offer to ERI, delete; each tool «Esposto»
  (`enabled`), risk, «Chiedi conferma» (= not `trusted`, with confirmation to turn it
  off); the agents that use it; **«Crea agente»**.
- **Templates** (`assist/mcp_client/templates.py`): ERI's own agents (ERI Chef ·
  Finance · Health: OpenAPI, default URL the compose service name, fixed slug because
  their presets name `oapi__<slug>__*`), home and self-hosted (Home Assistant's MCP
  server `<base>/api/mcp` · n8n · Paperless-ngx OpenAPI with `Token` auth), remote MCP
  servers (GitHub · Hugging Face · DeepWiki · Context7 · Cloudflare Docs), and «any
  MCP» / «any OpenAPI» (the full manual form). A template is fields to fill (URL,
  token…) and a body builder: it never carries a secret, nothing is trusted, and new
  servers default to **agents only** (`offer_to_eri: false`). Non-ERI templates get a
  free slug when theirs is taken; an ERI template with its slug taken is a 409.
  The server row remembers its `template` (column added in place).
- **«Crea agente»**: `GET /v1/mcp/servers/{id}/agent-draft` returns a pre-filled agent
  (nothing is created): for an ERI template, its packaged preset (the Studio installs
  it, or opens it when already installed); otherwise the «tool specialist» instruction
  template filled with the server's name and tools, `tools: ["<prefix><slug>__*",
  "ask_user"]`, starters — opened in the builder, saved only by the person.

| Method and path | |
|---|---|
| `GET /v1/mcp/templates?lang=` | `{groups, can_manage, templates: [{id, group, emoji, name, type, transport, url?, description, custom, auth_header, offer_to_eri, agent_preset, fields: [{key, kind: url|text|secret, label, placeholder, required, help, default}], added}]}` |
| `POST /v1/mcp/templates/{id}/test` `{values}` | managers only; probes without storing (as `POST /v1/mcp/test`) |
| `POST /v1/mcp/templates/{id}` `{values, name?, owner?, enabled?, offer_to_eri?}` | managers only; 201 the server (as `POST /v1/mcp/servers`); 422 `mcp.template_field` for a missing field |
| `GET /v1/mcp/servers/{id}/agent-draft?lang=` | `{preset, agent}` for a server the caller can see (404 otherwise) |

---

