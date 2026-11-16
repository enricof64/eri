## 245. Agents: tools by connector, the space an agent belongs to (2026-11-16, branch `feat/agent-connector-tools`)
Design: `docs/design/2026-11-16-agent-evolution.md` (phase P1 of five).

### 245.1 `tool_spec`
`POST`/`PATCH /v1/agents` accept `tool_spec` as the connector-level form of `tools`:
`{builtin: [names], servers: {<slug>: {mode: all|some|none, kind?, tools?: [raw tool names]}}, device: [names or "*"], other: [entries]}`.
It is **compiled** into the flat `tools` allowlist (`all` = `mcp__<slug>__*` / `oapi__<slug>__*`, `some` = the deterministic exposed names, `none` = nothing)
and never stored: every response carries the **derived** `tool_spec` (null when `tools` is null, i.e. every tool of the role). `tools` stays the only
enforcement point (`AgentTurn.allows`); versions, hub updates, bundles, presets and the Android app keep writing `tools`. Sending `tools` and a
non-null `tool_spec` together is a 422 (`agents.tools_conflict`). A connector need not be reachable at save time (a pattern for a server not connected
now was always accepted); at run time only the caller's own servers, or the space's, can match.

### 245.2 Space-aware picker
`GET /v1/agents/tools` in a work space lists only what the space can run: built-in tools in `SPACE_TOOLS`, the phone timer, the space's own connectors
(no `device:*` group entry). Outside a space nothing changes.

### 245.3 The space of an agent
`space_id` is returned by every agent response (null for a personal agent). An agent is created in the space of the request and never moved
(`space_id` stays out of `UPDATABLE`). `POST /v1/agents/{id}/copy-to-space {space_id, name?}`, called from the personal space on one's own personal agent,
creates a **copy** in a work space the caller belongs to: private, no `knowledge` (references may point at personal documents), tools kept only if the
space can run them (the rest listed in `meta.unmapped_tools`), the source untouched. Refused: from inside a space (422), somebody else's or a space agent (403),
a non-member (403/404), a project-scoped member (403). The Studio test chat (a draft) now works inside a space; its tools stay behind `SPACE_TOOLS`.

### 245.4 Memory (what is true, unchanged here)
An agent has no memory of its own: memory follows the request's principal (the person, or the space in a work space). A space agent reads and writes the
space's memory because the principal is the space (`orchestrator.py`: an agent that is not the space's own is replaced by plain ERI).

### 245.5 Connector templates
`sanity` (`https://mcp.sanity.io`) and `cloudflare-api` (`https://mcp.cloudflare.com/mcp`): bearer API token, `offer_to_eri` off. Verified against the vendors'
public docs on 2026-11-16. Vercel, Amplitude and Contentful are OAuth-only (not addable: the tool client sends static headers); Netlify and PostHog
token auth is not verified; Plausible has no official endpoint (design doc section 10).

### 245.6 Studio
Each connector group in the tools picker has an All / Some / None control (the flat list underneath is unchanged); the group of tools that belong to no
connector is labelled so; the edit screen shows the space of the agent and, for a personal agent, «Copy to a work space».


### 240.2 Onboarding (step 3, branch `feat/ios-parity-task-3`)
ERI Task on iOS shows the shared `:core:onboarding` screen when there is no profile (token, QR scan, sign-in with `oidcApp = "tasks"`)
instead of the «No server yet» text; the Task target gets the camera usage text. Rebase on the Chat agent's changes to the module when they land.

