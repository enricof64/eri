## 444. Agents: publishing by the administrator, per-person catalogue, services needed, origins (2026-11-24, branch `feat/chiara-agents`)

Problem: a new person (Chiara on ERI Chat) saw only the agents that happened to be public (ERI Agenda, ERI Viaggi) and nothing told her what an agent needed. Public agents showed up in everybody's list by themselves. Direction (owner's decision): nothing appears by itself; the administrator PUBLISHES, each person ADDS what they want, and the Studio says which services the agent needs and which of them THAT person has.

### 444.1 Flag

`AGENT_CATALOG=1` (default off: every public agent still shows up in everyone's list, byte for byte as before). On, `GET /v1/agents/tools` → `autonomy.catalog: true` and the web Studio shows the section. Clients never infer it.

### 444.2 Publishing (reuses `visibility`)

`visibility: private` (default) | `everyone` (= published). With the flag on:
- only an **administrator** may set `everyone` (403 `agents.publish_admin_only`); the owner withdraws with `visibility: private` (the agent leaves every roster at once);
- refused (422) while the agent has `knowledge` (the owner's documents, `agents.publish_has_knowledge`) or its own notes on (`agents.publish_has_notes`: notes live in the owner's memory scope);
- a work-space agent is never published here (its `everyone` is "members of that space");
- `meta.published = {by, at}` is stamped; it is shown as `published` in the agent JSON.

### 444.3 Catalogue and roster

- `GET /v1/agents/catalog` → published agents of OTHER people the caller may use, each with `added`, `origin`, `requires`.
- `POST /v1/agents/{id}/add` / `DELETE /v1/agents/{id}/add`: add to / remove from the caller's roster (`agent_prefs.added`, migration 9; per person; unhides). 404 `agents.catalog_off` while the flag is off; 422 for an agent of one's own account.
- `GET /v1/agents` (scope all): a published agent of someone else is listed only if added, or already used by the caller (`last_used_at`: those who were already chatting with ERI Agenda keep it). Using an agent by id stays allowed whenever it is published (unchanged `can_use`).

### 444.4 Services needed, per person

`requires: [{id, kind: server|connector, label, ok, link}]`, derived from the agent's tool list and checked against the CALLER: `oapi__<slug>__*` / `mcp__<slug>__*` → the caller's own tool servers (`mcp_store.for_owners(owners_for(p))`); `mail_*`, `calendar_*`/`agenda_brief`, `task_*`, `contact_info`, `browser_*` → whether the caller's own tool catalogue has them (a mailbox shows up only for who linked one). `link` is `tool_sources` or `connectors`; the Studio shows ✓/✗ per service, a button to the tool sources, and the line that a missing service is connected on the person's own account. At run time nothing changes: tools and tool servers already resolve on the caller (mail on the caller's mailboxes, servers by `owners_for(p)`), so a published agent runs on the data of whoever uses it. The administrator's tool servers (Chef, Finance, Health, Media, Unraid, Fiscale, Tarot, Trip) are owned by the administrator and are NOT visible to anyone else: a person without their own source gets "missing" and the agent cannot call it.

### 444.5 Origin

Every agent JSON has `origin`: `local` (made or installed here, bundled presets included), `published` (someone else's, offered by the administrator), `hub` (`hub_ref` not `bundled/…`). The Studio badges it.

### 444.6 Hub (already in place, §42.11-§42.12; used as is)

The Hub (`hub/` repository: `index.json`, `agents/<id>/{agent.json,meta.json,i18n/}`, `meta.requires.{eri_tools,tool_servers,connectors,device}`) is read SERVER-SIDE (`assist/hub/catalog.py`): only the hubs the operator configures (`SKILLS_HUB_URL`, `HUB_EXTRA_URLS`, official `enricof64/eri-hub`), host allowlist, 10-minute cache, import size limit, manifest validation and sha256; an agent is declarative configuration (prompt, tool list, starters) validated like a local one, never code. Items from a non-verified hub show «non verificato» and nothing is installed without the consent screen (permissions recomputed locally). In the Studio, hub agents already sit next to the bundled presets ("Agenti pronti", «Hub · …», with the missing tool sources). This SPEC adds the missing pieces beside them: the administrator's published agents and the shared `origin`. No new network code. Open point (not done): an `eri_tools`/`connectors` entry in a hub manifest is not yet checked against the person's connectors in the card (only `tool_servers` are); the same `requires` shape as 444.4 is the target.

### 444.7 Limits

Restoring an old version or importing a bundle can still carry `visibility: everyone` without the publish check (the agent only becomes public through the ordinary flows); app (mobile) screens: not in this PR, they only need `GET /v1/agents/catalog` and the add/remove calls.

### 444.8 Tests

`tests/test_agent_catalog.py` (fictional users): default private, admin-only publish, nothing appears by itself, add/remove per person, withdraw, own/private cannot be added, services checked on the caller (not the owner), no knowledge/notes when publishing, flag off = before, used agent stays, origins local/hub. `test_agent_triggers` expects schema version 9.
