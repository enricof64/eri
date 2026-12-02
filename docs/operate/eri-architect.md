[Index](README.md)

# ERI Architect: create agents and register tool servers from a chat

ERI Architect is an agent for the **owner** that builds other agents and connects tool servers while you talk to
it. It is **off by default**. Contract: SPEC §811.

## Turn it on

1. Set `ARCHITECT_ENABLED=1` in `brain-assist.env` and restart brain-assist. Who is the owner is decided by
   `MCP_OWNERS` (empty: `MAIL_OWNERS`). Nobody else sees the tools or the preset, and a service token never counts.
2. In the app: Agents → Presets → **ERI Architect** → Install. (It is a private agent of yours.)
3. Talk to it: «create an agent that keeps my recipes», «register the MCP server at https://…».
4. Turn it off again by removing the variable. Existing agents and servers it made stay: they are ordinary ones.

## What it does, step by step

| Tool | Changes something? | What it does |
|---|---|---|
| `agent_blueprint` | no | The schema and limits, your agents (name, summary, keywords), your servers and their tool names |
| `agent_draft` | no | Validates a draft with the real agent schema and the roster's routing check (keyword and summary collisions, empty tools, dangerous tools) |
| `agent_create` / `agent_update` | **card** | Opens an approval card with the exact diff. Creates the agent **disabled** and private |
| `mcp_register` | **card** | Registers an existing MCP/OpenAPI server: card with URL, auth header **name**, tools and read/write risk |
| `mcp_from_openapi` | **card** | Exposes an HTTP API through the built-in OpenAPI connector with an allowlist of operations; no code is written |
| `agent_test` | no | One question to an agent in a read-only sandbox; shows the answer and the tools used |

Nothing is written until **you press Approve** on the card (in the chat or on the phone). A typed «yes» approves
nothing. A new agent stays disabled until `agent_test` passed for exactly its current definition; enabling is its
own card.

## Where it lives (SPEC §814)

Only in the **Studio of the web dashboard and the desktop app**, signed in as the owner (a real login). The phone
apps and the LAN door never get it: the server refuses them. Turn it on: `ARCHITECT_ENABLED=1`, a vault key
(`MCP_SECRET_KEY` or `MCP_SECRET_KEY_FILE`, already needed for MCP secrets), restart, then Studio > Architect.

## Secrets (current)

Press **Secret** in the Architect zone (or paste a key: the server moves it to the vault and the chat keeps only
`{{secret:name}}`). The model never sees the value; rotate or delete it in the Architect zone. Undo of the last
applied change: `POST /v1/builder/undo` (button in the zone).

## Secrets (before §814, historical; the text below is superseded)

You never type a secret in the chat, and the model never sees one. For a server that needs a key, the card shows
the auth header **name** only; the server is registered **disabled**. After approving, open Settings → MCP servers,
type the value in the server's secret field and enable it. (A secret input inside the card was left out on purpose:
a link to the existing Settings screen is smaller and keeps the model out of the loop.) If a secret is pasted into
a chat anyway, the tool refuses the call without repeating it: rotate that key.

## Limits and the deny-list

- Generated agents are private, have no autonomy, no schedule, cannot consult agents, and need an explicit tool list.
- **Refused unless you name them** (`allow_dangerous`, then shown as a DANGEROUS line on the card): `home_control`,
  `azione_server`, `code_task`, `delegate_task`, `mail_send`, `mail_triage`, `paperless_upload`, `nextcloud_upload`,
  `whatsapp_trust`, `camera_look`, `camera_privacy`, `calendar_add`, `calendar_move`, `save_skill`,
  `credentials_for_page`, `browser_*`, `terapia_*`, `pay*`, `shell*`, `exec*`, `ssh*`.
- **Never allowed**: the Architect's own tools, `consult_agent`, and catch-all patterns (`*`, `mcp__*`, `oapi__*`,
  `device:*`).
- At most `ARCHITECT_MAX_WRITES` cards per conversation. Not available in a temporary chat, in a work space, or in a
  read-only evaluation turn.
- Servers it registers are **not offered to plain ERI** (`offer_to_eri` off): only agents that list their tools use them.
  Each write tool of an MCP/OpenAPI server still needs its own approval at call time.
- Addresses go through the normal SSRF guard: a private or loopback address is refused unless you allow-listed it
  (`MCP_ALLOWED_NETWORKS`).

## What it does NOT do

- It does **not write or run code**, and does not start containers or edit compose files. «Create a new MCP
  server» means: expose an API that already has an OpenAPI document (or register an MCP server that already
  exists). A server that needs custom code is yours to write.
- A pasted OpenAPI document only helps choose operations; the connector reads the document from its URL.
- The card shows the diff clipped to 1000 characters; the full diff is in the chat message under the card, and
  the card carries a hash of the definition that the executor re-checks.

## Audit

Every proposal, approval and execution writes one line to the logger `brain-assist.architect.audit`
(who, operation, target, definition hash; never a secret). Agents it created carry `meta.architect`.

## Rollback

`ARCHITECT_ENABLED` off. A created agent goes to the agent trash when deleted (30 days); each edit is a version you
can restore in the agent editor. A server is deleted in Settings → MCP servers.
