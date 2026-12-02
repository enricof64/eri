## 814. ERI Architect in the Studio, on a shared builder engine (2026-12-02, branch `architect-engine`)

Owner decision 02/12: switch the Architect (§811) on, as a chat zone of the Studio in the web dashboard and the
desktop app (which embeds it), never in the phone apps; secrets pasted in the chat go to a vault; the same
Architect opens inside an agent's page; one engine shared with a future setup assistant.

### 814.1 Engine
`assist/builder/`: `gate` (flag, owner, surface), `vault`, `capture`, `turnguard`, `profiles`, `changeset`,
`routes`. `assist/architect.py` and `tools/architect.py` are the `architect` profile. Profile `setup` (ERI Brain
settings: configure the server, connect Nextcloud by chat) is an INTERFACE ONLY (`profiles.SETUP`, flag
`BUILDER_SETUP_ENABLED`, `profiles.require("setup")` answers 501): it will reuse change sets, cards, vault and undo.

### 814.2 Surface and owner (server side)
`gate.surface_ok`: `identity_source == "oidc"`, a real dashboard login. The desktop app carries the same
oauth2-proxy cookies (§208). The phone apps use bearer tokens, the LAN door is `lan`: both refused. The `client`
a socket declares is never used (self-declared). Effects: tools not offered; preset shelf, `GET /v1/agents`,
`GET /v1/agents/{id}` hide the Architect; a turn of any agent holding builder tools is 403 `builder.surface`
(`turnguard`); `/v1/builder/*` is 404; a card of kind `architect` cannot be approved from an app token.
No Kotlin change is needed.

### 814.3 Secrets
Vault: `builder_secrets` in `BUILDER_STORE` (`/data/builder.sqlite`), Fernet with the MCP key
(`MCP_SECRET_KEY`), bound to owner and name. Two ways in: the Studio's Secret button (`POST /v1/builder/secrets`,
never the chat socket) and a safety net, `turnguard`, which runs right after the turn's agent is known, before
history binding, title, memory or model: credential-looking text becomes `{{secret:captured-N}}` (without a key or
past 30/hour it is dropped, `«secret removed»`). The client gets `user_text_redacted` to replace its bubble. The
model sees names/labels only (`agent_blueprint.secrets`); `{{secret:x}}` is valid only as `secret_ref` of
`mcp_register`/`mcp_from_openapi` (with `auth_header`) and is refused inside agents. The executor resolves it at
apply time into the MCP server's own encrypted field; cards and payloads carry the reference. Rotate (`PUT`) and
delete (`DELETE`) in the Studio. Audit logger `brain-assist.builder.audit`, never a value.

### 814.4 Change sets, undo, limits
Typed ops: `agent_create|agent_update|agent_copy|agent_restore_original|mcp_register`. Each applied op writes a
journal row (`builder_changes`: who, what, when, hash, undo data). `POST /v1/builder/undo` reverses the newest
applied set and refuses (409) when the thing was edited afterwards. Limits: `ARCHITECT_MAX_WRITES` cards per
conversation, `BUILDER_MAX_CHANGES_PER_HOUR` (20) per owner. The Architect cannot edit or copy itself or any agent
holding builder tools (propose and execute). Builder conversations never feed the memory.

### 814.5 Catalogue agents
A preset/hub install is already the owner's copy: the upstream template is never written. `agent_update
restore_original=true` returns it to the installed item (`hub.update.restore_original`, tools limited to what was
consented; else the first version). An agent the owner may only use (published by someone else) is customised by
`agent_copy` first (private, disabled).

### 814.6 Tests
`tests/test_builder.py`: scripted-LLM end to end on `POST /v1/assist` (create from chat, pasted key absent from
model context, history, cards, logs and data files, modify by diff, rollback, app/non-owner/LAN refusal,
self-edit, copy/restore, hourly cap). Eval on the local model: `brain-assist/scripts/architect_eval.py`.
