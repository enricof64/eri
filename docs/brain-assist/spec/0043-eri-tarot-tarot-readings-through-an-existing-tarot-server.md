## 43. ERI Tarot — tarot readings through an existing Tarot server (2026-10-13, branch `feat/eri-tarot`)

An agent that drives a **Tarot** install the person already runs (a separate project:
FastAPI + Postgres + a web app, with its own MCP server `tarot-mcp`). The person dictates
or photographs the cards they drew; ERI Tarot fills in the spread in Tarot, Tarot runs its
own multi-phase analysis, and ERI Tarot gives that analysis back **verbatim**, with the
link to the reading in Tarot's web app, then offers to add the reading to a **percorso**
(Tarot's *topic*). Nothing new runs inside brain-assist: one MCP tool-server template and
one packaged preset.

### 43.1 Pieces

| Piece | Where | |
|---|---|---|
| Template `eri-tarot` | `brain-assist/assist/mcp_client/templates.py` (§19.8, group `eri`) | type `mcp`, URL `{base}/mcp` (default base `http://tarot-mcp:8766`), fixed slug `tarot`, `Authorization: Bearer {token}` (required: an `sbmcp_` token created for ERI), `timeout_s` 120, agents only, preset `eri-tarot` |
| Preset `eri-tarot` | `brain-assist/presets/eri-tarot.json` (§17.7 shelf) | 🔮, Italian instructions, tools = `mcp__tarot__…*` patterns + `ask_user` |
| Tool server | Tarot's own repository, `mcp/` (not in this repo) | FastMCP; reads carry `readOnlyHint` (no approval), writes do not |

The preset's tool list is **patterns only** (`mcp__tarot__create_reading*`,
`mcp__tarot__list_*`, …): a literal name would be dropped by an install made before the
server is registered (§17.7, `unmapped_tools`). It reaches the reading flow (spreads,
cards, create/analyse/wait/get, percorsi, notes, corrections) and nothing destructive or
off-topic: no `delete_*`, expert sessions, chats, daily draws, projects, topic edits.

### 43.2 The conversation

1. Collect question, spread (if ambiguous — «I drew 5 cards» — `list_spreads` and an
   `ask_user` card with the spreads of that size; `get_spread` for the positions), card per
   position with orientation, the **bottom-of-deck card**, fallen and clarifying cards. A
   photo is read by the model (vision); uncertain cards are asked, never guessed. The agent
   never draws or invents cards (Tarot's own rule, repeated by its MCP server).
2. Summary table and `ask_user` «Registro così e faccio partire l'analisi?».
3. `create_reading(…, bottom_card, fallen_cards, analyze=true)`: one write, so **one phone
   approval** (or the inline card, §26.3) for creation + start of the analysis. After the
   approval the conversation continues by itself (§26.5).
4. `wait_for_analysis` (read-only, waits server side up to ~100 s, under the 120 s server
   timeout) until Tarot's status is `complete`; progress is reported otherwise.
5. Tarot's synthesis, unchanged, plus `link` (`<TAROT_PUBLIC_URL>/reading/<id>`).
6. `list_topics` + `ask_user` «Vuoi aggiungerla a un percorso?» (most relevant percorsi,
   «Nessuno», free text for a new one) → `add_reading_to_topic` (a write: approval).

### 43.3 Who is calling (multi-user)

Tarot has profiles (`GET /users`), not accounts. `tarot-mcp` attributes each call to a
profile and acts **only** on it (readings, percorsi, sessions, daily draws of others are
"not found"; `user_ids` naming someone else is refused):

1. the **signed broker identity** (§32, `X-Brain-Identity`), verified with
   `TAROT_BROKER_JWKS` (`http://brain-assist:8000/v1/broker/jwks`) and audience
   `TAROT_BROKER_AUDIENCE` (= the URL the server is registered with, default
   `http://tarot-mcp:8766/mcp`); present but unverifiable → refused;
2. otherwise the `sbmcp_` token's own scope (a personal token acts as its person; a
   service token `all` keeps Tarot's historical behaviour for its other clients).

Person → profile is the Tarot operator's `TAROT_USER_MAP` (`alice=1,bob=2`); an
identified person who is not in the map is refused. So one registration (owned by an
`MCP_OWNERS` member or a shared account, §19) serves every person who can use it, each on
their own profile; the template's token only lets brain-assist in. No ERI Brain
connector is needed: Tarot holds no per-person secret to broker.

### 43.4 Operator steps

- brain-assist must reach `tarot-mcp` (same Docker network) and `netguard` must allow it:
  `MCP_ALLOWED_HOSTS=…,tarot-mcp` or a covering `MCP_ALLOWED_NETWORKS`.
- An `sbmcp_` token for ERI (dashboard → MCP tokens); Studio → «Sorgenti di strumenti» →
  ERI Tarot (base URL + token) → «Crea agente» installs the preset.
- In Tarot's environment: `TAROT_USER_MAP`, `TAROT_PUBLIC_URL`, and the two
  `TAROT_BROKER_*` (defaults above).

