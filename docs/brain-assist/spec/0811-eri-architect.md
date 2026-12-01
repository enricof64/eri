## 811. ERI Architect: create and configure agents and MCP servers from a chat (2026-12-01, branch `architect-agent`)

The owner asked: «a chat where I talk with my local model, I ask it to create a new agent giving the info, and it
sets it up; it may need server access, e.g. to create an MCP server». This is a small cut of
`docs/design/2026-11-17-conversational-setup.md`: one owner-only specialist, six tools, every write behind an
approval card. Flag `ARCHITECT_ENABLED`, default **off** (docs/operate/eri-architect.md).

### 811.1 Shape

- An agent preset `eri-architect` (private, installed by the owner from the presets shelf; hidden from everybody else
  and while the flag is off, `agents.routes._packaged_for`). Its tools are built-in tools registered in `REGISTRY`,
  never in `CANONICAL`, with `ServerTool.allow = architect.visible_to` (flag + owner), so the plain ERI block and
  other agents' catalogues do not change.
- Gate (`architect.refusal`), checked by every handler and again by the executor: flag on, `authz.is_owner`
  (`MCP_OWNERS`/`MAIL_OWNERS`; a service token and a work-space principal never are), not a temporary chat (§713),
  not an eval turn (§162). Offering a tool is not authorisation.
- Writes only PREPARE: a frozen payload with a hash, an approval of kind `architect` (never automatic: not an `mcp`
  kind, so §225 asks; in `NO_BATCH_KINDS`; no «remember»). The executor runs after Approve as the owner, re-checks
  flag, owner and hash, and writes through the existing routes (`agents.routes.create_agent/patch_agent`,
  `mcp_client.routes._create`), so every existing validation still applies.

### 811.2 Tools

| Tool | Effect |
|---|---|
| `agent_blueprint` | read: schema, limits, deny-list, builtin tool names, the owner's agents (name, summary, keywords, disabled) and servers with tool names and risk (server-sourced text fenced as untrusted) |
| `agent_draft` | read: the real `agents.service.validate` + summary/keywords/instructions rules + routing report (`consult.matches` over the real roster: keyword clashes, summaries too close, probes that miss or are contested) + deny-list. Returns the normalized preview and a hash |
| `agent_create` | card; creates private, **disabled** (`archived`), no autonomy. Idempotent by name |
| `agent_update` | card with old/new per field; `enable=true` only alone and only after a passing `agent_test` of the CURRENT definition (1 h) |
| `mcp_register` | card with URL, auth header NAME, tools and risks (probed without any secret); registered with `offer_to_eri` off, and **disabled** when it needs a secret |
| `mcp_from_openapi` | lists operations (fenced) or, with an allowlist, a card registering an `openapi`-type server. Non-GET/HEAD operations need an explicit `write_operations` flag |
| `agent_test` | one question in a read-only turn (`channel.eval`, `agent_draft` of the stored agent, consult sub-turn): nothing recorded, writes refused; shows answer and tools used; a failure keeps the agent disabled |

### 811.3 Decisions

- **No new server wrapper, no model-written code.** The MCP registry already has the config-driven connector the
  design asked for: a server of type `openapi` (§19.7) turns a chosen allowlist of operations of an OpenAPI document
  into tools, in process, with the SSRF guard (`netguard`: pinned address, no redirects), size caps and timeouts.
  `mcp_from_openapi` is a registration of that, so there is no container and no compose snippet to apply, and
  nothing starts without the owner. A server that needs real code is out of scope (the agent says so).
- **Secrets by link-out, not by a secret field in the card.** The card shows the header NAME; the value is typed in
  Settings → MCP servers (the existing write-only, encrypted field). Adding a secret field to the shared card in
  Kotlin and the web was the bigger change and gained nothing. The card also shows at most 1000 characters of diff
  (the approvals store limit); the full diff goes in the chat message, and the payload hash binds what is approved.
- The deterministic untrusted fence of §39 (`wrap_untrusted`) is used rather than a per-call nonce: the repository
  keeps it deterministic for the prompt cache and the loop guard.
- «Disabled» is `archived` (hidden from the picker, the roster and `consult_agent`); the owner can also enable by hand.

### 811.4 Security properties (all tested in `tests/test_architect.py`)

Owner only enforced server-side (not offered, refused at execution, executor re-checks); flag off = nothing exists;
temporary chat and eval refused; no secret in arguments, results, card, logs or the stored agent (key names and
credential-looking text are refused without being echoed); SSRF refused before any request or card; write operations
need explicit flags; a deny-list of dangerous tools refused unless the owner names them (shown on the card), the
Architect's own tools and catch-all patterns never allowed; fields such as autonomy, visibility, budget and
knowledge cannot be set; three cards per conversation; payload tampering detected; stale update refused; a
disabled agent is enabled only after a passing sandbox test; one audit line per proposal, approval and execution
(`brain-assist.architect.audit`).

### 811.5 Not done

A secret input field inside the approval card; a pasted OpenAPI document as the stored spec; creating a server that
needs code; enabling the agent for other people (visibility stays `private`); an eval case for the tools.
