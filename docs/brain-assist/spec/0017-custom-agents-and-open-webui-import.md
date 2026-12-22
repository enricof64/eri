## 17. Custom agents and Open WebUI import (2026-10-07, branch `feat/p10-agents`)

An **agent** is a named preset of ERI, like Open WebUI's custom "models" or a
custom GPT: name, emoji + colour, description, instructions, model, a **tool
allowlist**, reference documents and starter prompts. It is picked when a chat
starts (default: plain "ERI") and shown as a badge in the conversation header.
Code: `assist/agents/` (`store.py`, `service.py`, `routes.py`),
`assist/importers/owi.py`, `scripts/import_openwebui.py`; tests
`tests/test_agents.py`, `tests/test_import_owi.py`.

### 17.1 Model
| Field | |
|---|---|
| `id, owner` | owner = the creator or a shared account it belongs to (like projects, §16.6) |
| `name` (≤ 80), `description`, `emoji`, `color` (`#rrggbb`) | |
| `instructions` (≤ 8000) | go in the **user** message of each turn, never in the system prompt |
| `model` | `null` (the router decides) or one of `models_allowed`; a turn's own `model` (the "Reason" toggle) still wins |
| `tools` | `null` = every tool of the caller's role; `[]` = none; names or **patterns** (`fnmatch`: `web_*`, future MCP tools such as `mcp_media_*`). Phone actions are `device:<name>` / `device:*`. Literal names must be tools the creator has (owner-only tools are not offered to others); patterns may name tools that do not exist yet |
| `knowledge` | references: `{type: "document", id: <RAG doc_id>}` or `{type: "nextcloud", path: "/Folder"}` (a string starting with `/` is a path, any other string a doc id) |
| `starters` (≤ 8) | starter prompts shown in an empty chat |
| `visibility` | `private` (owner and, for a shared account, its members) or `everyone` (every profile can use it, only the owner edits it) |
| `archived`, `source` | `source = "openwebui"` for imported agents; `unmapped_tools` lists what the import could not map |

Separate SQLite file `AGENTS_STORE` (default `/data/agents.sqlite`) with its own
migration list (no version clash with the history's). A conversation is bound
through `meta.agent_id` (no history migration); conversations expose `agent_id`.

### 17.2 API (`/v1/agents`, Bearer or the dashboard proxy; nginx forwards `agents|agents/.*`)
| Method and path | |
|---|---|
| `GET /v1/agents?scope=mine\|shared\|all&archived=` | own + shared accounts' + (`all`) public agents, by name; each has `editable`, `shared` |
| `GET /v1/agents/tools` | `{tools: [{name, description, kind: server\|device}], models: [{id, label, kind: fast\|reasoning\|other, …}]}` — the editor's checklist. `models` is the chat composer's list (`GET /v1/models/registry?use=chat`: the default model first with `kind: fast`, then the caller's visible models with the same fields; hidden aliases and thinking variants left out); only if the registry cannot be read, the legacy `ASSIST_MODELS_ALLOWED`. An agent may pin the default model, a registry chat model the caller may use, or (legacy) an `ASSIST_MODELS_ALLOWED` id |
| `POST /v1/agents` · `GET/PATCH/DELETE /v1/agents/{id}` | create (`owner?`), read, partial update, delete (bound conversations continue as plain ERI) |
| `POST /v1/history/conversations` · `PATCH …/{id}` | accept `agent_id` (`null`/`"none"` = unbind); 404 for an agent the caller cannot use |
| turns: `POST /v1/assist`, WS `text`/`audio_end` | optional `agent_id` = override for this turn (`"none"` = plain ERI); on a **new** conversation it binds the agent |

Errors: `404 agents.not_found`, `403 agents.forbidden` / `scope.denied`, `422 agents.*_invalid`,
`agents.tool_unknown`, `agents.name_required`.

### 17.3 Turn assembly and prompt cache (decision, measured 2026-10-07)
> **2026-11-27, §692:** with `AGENT_TOOLS_MODE=scoped` (default `legacy`) the block an agent turn declares is no longer the role's: only its list, `ALWAYS` and the general set. What follows is the `legacy` behaviour and the reason it was chosen at 3.4k tokens, not at today's ~30k.

Qwen's template renders `# Tools` **before** the system prompt, so a different tool
set is a different prefix. Two options were measured on `qwen38-27b` (llama-swap,
17 tools + system prompt, `--parallel 2 --kv-unified --cache-reuse`):

| Request | prompt tok | cached | time |
|---|---|---|---|
| full tool block, warm | 3422 | 3383 | 345 ms |
| **subset** (3 tools, as a per-agent block), first call | 1539 | **0** | 1939 ms |
| subset, second call | 1540 | 1502 | 351 ms |
| **full block + allowlist line** in the user message | 3439 | **3383** | 381 ms (+16 tokens) |

In the harness (dev instance, real prompt): an agent on the **same model** as plain
ERI reused 2975 of 4355 prompt tokens (only its instructions, ~1.4k tokens, were
new); an agent pinned to `eri-high` gets **its own** prefix whatever the tools
(the `reasoning_effort` sentence is rendered at byte 0): 0 cached / 5.0 s cold,
4387 of 4391 / 0.9 s warm.

**Decision**: the offered tool block stays the role's, byte for byte; the agent's
allowlist is enforced at **execution** (a call outside it — or outside the role —
gets "strumento non disponibile" and never runs; phone actions outside it are not
sent to the phone) and the user message tells the model which tools it may use
(`[Tools enabled for this agent: …]`, or "no tools"). Brain prefetch and
router prefetches are skipped for tools the agent does not allow. Per-agent tool
blocks would be cold for every agent and compete with ERI's prefix for the two
cache slots; the cost of the chosen way is ~16 tokens and the occasional refused
call. Prefer the default model for agents unless reasoning is the point.

**Continuation line (2026-10-14).** From the second turn of a conversation on (history
or condensed summary present), the agent block ends with `[This message continues the
conversation above: … do not start over from the first step of your instructions.]`.
The instructions are repeated just before the user's words at every turn, and a short
follow-up («voglio mangiare in fretta», with a steak already in the oven) was read as a
new request: ERI Chef proposed other dishes. Replayed on that turn (`qwen38-27b`, no
thinking): 0/5 answers kept the dish without the line, 2/3 with it, 3/3 with it and the
updated ERI Chef preset (section «IN CUCINA ADESSO»).

Knowledge: `eri-rag-api` has no per-document filter, so the turn searches
`AGENTS_KNOWLEDGE_SEARCH` (40) chunks of the caller's documents and keeps those of
the agent's references (doc id equal, or Nextcloud path under the folder); up to
`AGENTS_KNOWLEDGE_CHUNKS` (4) excerpts, `AGENTS_KNOWLEDGE_CHARS` (2400) chars, in
the user message, within `AGENTS_KNOWLEDGE_TIMEOUT_S` (default `ASK_BUDGET_S`).

### 17.4 UI
Android chat app and the dashboard's Chat tab: the agent gallery (§17.6; it
replaced the picker), agent badge in the conversation header, starter prompts in an empty
agent chat, and the agent editor (list, create/edit/delete: emoji, colour,
name, description, instructions, model fast/reasoning/default, tool checklist
from `/v1/agents/tools` with "all tools" / "no tools", starters, visibility).

### 17.5 Import from Open WebUI
Read-only on Open WebUI's side; idempotent. Endpoints (Open WebUI's own export
file — a bare JSON list — is accepted too):

| | |
|---|---|
| `POST /v1/agents/import/openwebui` `{models[], ids?, dry_run, update, tool_map?}` | custom models (with a base model, or those in `ids`) → agents (`source_key openwebui:<id>`); tool ids mapped through the generic `TOOL_MAP` (capability `web_search`→`web_search, read_url`, capability `memory`→`ask_brain, remember`, `weather`, `fetch`→`read_url`…) plus `OWI_TOOL_MAP` (env, JSON) and the request's `tool_map` for installation-specific tool servers; the rest → `unmapped` |
| `POST /v1/history/import/openwebui` `{chats[], dry_run, update, project = "Open WebUI", category = "imported"}` | chats → conversations (`channel openwebui`, `channel_key openwebui:<chat id>`, ≤ 200 per request): titles, timestamps, pinned/archived, **branches** (regenerations become siblings) and the active leaf kept; reasoning and tool-call `<details>` blocks stripped (tool names kept in `tools`), empty/error answers skipped (their children re-attached); attachments as metadata; chats held with an imported model bound to its agent. `update` replaces chats changed in Open WebUI, **never** one continued here |

New category **`imported`** (§16.5): its own tab in the chat UIs. CLI:
`scripts/import_openwebui.py --db webui.db --user <e-mail|name|id> --url … --token-file … [--models id,…] [--tool-map JSON|file] [--commit]`
(dry run without `--commit`; opens the DB with `mode=ro`; prints counts only).

### 17.6 Agent gallery (2026-10-12, branch `feat/agent-gallery`)
The agent dropdown is replaced by a **gallery** (Android: the «Agenti» page of
the side panel; web: the `agents` view of the Chat tab). The header's agent
name/emoji opens it too; tapping a card starts a **new chat** with that agent
(starters shown as chips in the empty chat) or, if the person turned on
«Riprendi l'ultima chat» (per device), reopens its `last_conversation_id`.
Sections: **Recenti** (≤ 6, by the person's `last_used_at`; hidden while
searching), **Tutti** (the assistant's card first, then own → shared → public by
name, then «+ Nuovo agente»), **Nascosti** (collapsed). Search: every word in
name or description, accent-insensitive. Card menu (long press / ⋮ on Android,
⋯ on the web): Modifica (`editable`), Duplica, Nascondi/Mostra, Elimina
(`deletable`, with confirmation).

**«Nuova chat» always starts with plain ERI** (2026-10-13): from the button,
the menu, after deleting a chat, from a note, on both clients. The agent of the
previous chat is never carried over and no client remembers a "current agent"
for new chats (the web's old `sb-chat-agent` key is dropped); the only
exceptions are a project's `default_agent_id` (§17) and a gallery tap.
Reopening a conversation keeps its own `agent_id`. The server keeps no
per-person default agent either: `last_used_at` only orders **Recenti**.

Per-person state lives in `agent_prefs (user_id, agent_id, hidden,
last_used_at, last_conversation_id)` (agents store, migration 2): a shared or
public agent is hidden/recent for each person separately; deleting an agent
drops its rows. Every turn run with an agent records the use (and the
conversation) for the caller.

| Method and path | |
|---|---|
| `GET /v1/agents` | each agent also has `deletable`, and the caller's `hidden`, `last_used_at`, `last_conversation_id` |
| `PUT /v1/agents/{id}/prefs` `{hidden}` | the caller's own view; any agent it can see (404 otherwise) |
| `POST /v1/agents/{id}/used` | picked in the gallery: first in «Recenti» before the first message |
| `POST /v1/agents/{id}/duplicate` `{name?, owner?}` | private, editable copy for the caller (or a shared account it belongs to); literal tools it lacks are dropped into `unmapped_tools` |
| `DELETE /v1/agents/{id}` | owner / member of the owning shared account, **or an admin for an agent published to everyone** (a private agent of someone else stays a 404) |

### 17.7 Agent Studio (2026-10-13, branch `feat/mcp-section`)
A **separate place to build agents**, distinct from the gallery (§17.6) where people
pick who to talk to. Web: the «Studio» entry of the Chat side panel (`studio` view,
`js/chat/studio-ui.js`, pure helpers `js/chat/studio.js`); the gallery's «Modifica»,
«Duplica» and «+ Nuovo agente» open the Studio's builder. Sub-views: **Agenti** (mine /
of my shared accounts / published by others), **Catalogo** (instruction
templates, the packaged agents, import from file), **Sorgenti di strumenti** (§19.8).

Android (ERI Chat): the «Studio» entry of the side panel (`ui/StudioUi.kt`, pure helpers
and view model in `studio/`) with the same three tabs; the builder is the agent editor
(`AgentEditor`) with templates, «Aiutami a scriverle» (one undo), tools grouped by
source, versions and export (share / copy / save as a file); import pastes the JSON or
picks the file; the account menu's «Strumenti MCP» opens «Sorgenti di strumenti»
(templates, «Crea agente»). The test chat is web only.

**Builder** (full page): identity (emoji, colour, name, description); instructions
with **templates** and **«Aiutami a scriverle»** (the model drafts or improves them from
name, description, current instructions and tools — nothing is saved, the person
reviews; one level of «Annulla»); model; **tools grouped by source** — ERI's
built-in tools, one group per connected MCP/OpenAPI server (ERI Chef, Finance, Health,
media… and the person's own), the phone (`device:<name>` one by one or `device:*`) —
where selecting a whole server stores its pattern (`oapi__chef__*`, so tools added
later are included) and unticking one tool expands the pattern; each write tool
shows its **approval** state, which an MCP manager can switch from there (server-wide,
the same `PATCH /v1/mcp/servers/{id}/tools/{tool}` `{trusted}` as §19, with the same
confirmation); knowledge (§17.1 references) and starters; who can use it (owner:
me or a shared account I belong to, on creation; `private` / `everyone`); versions,
duplicate, export, delete.

**Test chat** next to the form: it runs the **unsaved** agent. The client creates a
scratch conversation and sends each turn with `agent_draft` (the form's name,
instructions, model, tools, knowledge) instead of `agent_id` — WebSocket `text` and
`POST /v1/assist` both accept it. The server validates it with the **caller's**
principal exactly like a saved agent (unknown or owner-only tools → 422
`agents.tool_unknown`), never stores it, never binds the conversation to it, never
records it as «recent», and **a draft turn never feeds the end-of-conversation memory**
(§14). The client deletes the scratch conversation when the test restarts or the
builder closes.

**One preset format.** Export and import use exactly the JSON of the packaged agents
(`integrations/mealie/agent/eri-chef.json`, `integrations/portfolio-tracker/…`, `integrations/open-wearables/…`,
`brain-assist/presets/eri-agenda.json`): `name, emoji, color, description,
visibility, model, tools, starters, instructions` (+ `knowledge` when set; packaged presets also `lang` and `i18n`, §17.8). Owner, id,
dates and per-person state are never in it. An import is always **private**; literal
tools the caller does not have are dropped into `unmapped_tools` (as for a duplicate);
a model the server does not allow falls back to the default; patterns stay.

**Packaged presets**: the image copies `brain-assist/presets/*.json` and the agents'
presets to `/app/presets` (`AGENT_PRESETS_DIR`, `:`-separated, default that folder; in
the repository `brain-assist/presets` + `*-agent/agent/`). The shelf shows which tool
servers each preset needs (`oapi__<slug>__…` → `<slug>`) and which are missing.
Installing is once per owner (`source_key = preset:<id>`).

**Versions**: every create/edit/import/duplicate/restore stores the agent's preset as
a new version (agents store, migration 3, `agent_versions(agent_id, n, snapshot,
created_by, created_at, note)`, the last 30 kept, never the hub base; a deleted agent keeps them in the trash, §185.3). An agent created before the Studio
gets its current state as version 1 before the first edit. Restore = a new version
(nothing is lost), re-validated for the caller like an import.

| Method and path | |
|---|---|
| `GET /v1/agents/tools` | entries also carry `group` (`builtin` · `<protocol>:<slug>` · `device`); server tools `server_id`, `server_slug`, `tool`, `risk`, `needs_approval`, `trusted`; one `device:<name>` per phone action, `device:*` last |
| `GET /v1/agents/templates?lang=` | `{templates: [{id, emoji, name, description, instructions, starters, tools}], presets: [{id, name, …, servers, missing_servers, installed_id}]}` |
| `POST /v1/agents/presets/{id}/install` `{owner?}` | 201 a private agent; 409 `agents.preset_installed`; 404 unknown preset |
| `POST /v1/agents/import` `{preset, owner?}` | 201 a private agent from a preset JSON |
| `GET /v1/agents/{id}/export` | the preset of an agent the caller can use |
| `GET /v1/agents/{id}/versions` | editors only (403 for a public agent of someone else) |
| `POST /v1/agents/{id}/versions/{n}/restore` | editors only |
| `POST /v1/agents/instructions` `{name?, description?, instructions?, goal?, tools?, starters?, lang}` | `{instructions}`; 422 `agents.writer_empty` without name/description/goal/instructions |

**Agents and servers made before the Studio.** `installed_id` (here and in `GET /v1/hub/catalog`) and the «already installed» 409 of both install routes read the owner's agent keyed `preset:<id>`, else the owner's ONE non-archived personal agent with no `source_key`/`hub_ref` named like the preset (any language, case-insensitive; two such agents = none). At startup `studio.startup_reconcile()` makes that link permanent (idempotent, writes only NULL fields, logs each row): it sets `source_key=preset:<id>` + `hub_ref=bundled/<id>` on those agents, `hub_ref` on agents already keyed `preset:<id>`, and the NULL `template` of tool servers whose fixed slug and kind are an `eri` template's (`chef` → `eri-chef`…); `GET /v1/mcp/templates` computes `added` the same way. Nothing is merged or deleted.

### 17.8 Preset languages (2026-10-14, branch `feat/agents-i18n`)

Same philosophy as the rest of the product: an agent is written once and ships one text per
language; the person's language picks it. Code: `assist/agents/studio.py` (`languages`,
`localize`, `pick_lang`, `switch_language`).

**Format.** A preset may add two keys after the usual ones: `lang` — the language of its texts —
and `i18n: {<lang>: {name?, description?, instructions?, starters?}}`. Tools, emoji, colour,
model and knowledge are shared. Language codes are normalised to their first part (`en-GB`,
`en_US` → `en`); at most 12 languages; entries with wrong types are ignored. Every packaged
preset (`eri-agenda`, `eri-tarot`, `eri-chef`, `eri-finance`, `eri-health`) is `lang: "it"` with
a complete `i18n.en`; tests check that every tool and parameter name of the Italian
instructions is also in the English ones. The hub's agents
([second-brain-hub](https://github.com/enricof64/eri-hub): `agent.json` +
`i18n/<lang>.json`) map to the same thing: `agent.json` + `lang` (first of `languages`) +
`i18n`.

**Choice.** The caller's language when the preset has it, else English, else the preset's own;
a key missing from the chosen variant falls back to English, then to the base text. With **no
language asked** (older apps) the preset's own language is used, as before.

| Method and path | |
|---|---|
| `GET /v1/agents/templates?lang=` | each preset card is in that language and adds `lang` (shown) and `languages` |
| `POST /v1/agents/presets/{id}/install` `{owner?, lang?}` | installed in the chosen language |
| `POST /v1/agents/import` `{preset, owner?, lang?}` | same, for a preset file |
| `PUT /v1/agents/{id}/language` `{lang}` | editors: the agent's name, description, instructions and starters become that language's; a new version (note `language <lang>`), so the previous texts can be restored; 422 `agents.no_languages` (installed without variants), `agents.language_unknown` |

The agent keeps `meta.lang` and `meta.i18n` (every language's resolved texts); agents expose
`lang` and `languages` (never the texts). **Export** adds `lang`, and `i18n` only while the
agent's texts are still the installed ones of its language (after an edit the other languages
would describe a different agent). Restoring a version brings back its `lang`. A switch
overwrites edits made in the previous language (they stay in the versions).

Clients: the web Studio sends its language on install and import and shows «Lingua dell'agente»
in the builder for an agent with more than one language; Android (ERI Chat) sends the Studio's
language on install (shelf and «Crea agente» from a server) and import. Switching language is
web only for now.

