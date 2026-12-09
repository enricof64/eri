## 852. Hub discovery: ERI finds a skill or an agent for a hard task and offers it (2026-12-08, branch `feat/hub-discovery`)

The public hub (SPEC §42.9, §42.12) holds hundreds of skills and agent presets, and a person cannot know what exists. Phase 1 lets ERI **search the
hub on demand** and **offer** an item; the person decides with one tap. Design note, threat model and what stays for phase 2:
`docs/design/2026-12-08-hub-discovery.md`.

### 852.1 Contract

- **Three tools** (`assist/hub/tools.py`), declared at the tail of the canonical list (the cached prefix does not move) and members of the chat
  pack `skills` (the pack index line tells ERI the Hub exists; that line is the only prompt text added):
  - `hub_search(query, kind?)`: 2-6 English keywords; at most 8 results (`kind id — name: description [tags] (flags)`). Read-only.
  - `hub_describe(id, kind?, hub?)`: licence, version, official or not, bundled files and scripts, tools that WRITE, an excerpt of the text.
    Read-only; says when the person already has the item.
  - `hub_propose_install(id, kind?, hub?, why)`: **installs nothing**. It freezes what was reviewed `{hub, kind, id, sha256, commit,
    files_sha256, tools}` with a hash and creates an approval card (`kind: hub_install`, same flow, nonce, limits and phone path as the other
    cards, §157, §811). A typed «yes» approves nothing; the model has no tool that approves.
- **Offered** to a person's own conversations only: never to a shared account's conversation, a service token, a channel role or a work space
  (an install is personal); only when suggestions are on and at least one hub is configured (`SKILLS_HUB_URL`, `HUB_EXTRA_URLS`: the operator's
  choice; no tool takes a URL).
- **Setting**: `HUB_DISCOVERY` (default `on`) is the install's default; each person overrides it (`PUT /v1/skills/settings {hub_suggest,
  hub_suggest_reset}`, reported as `hub_discovery {enabled, default, custom}` in `GET /v1/skills`; Studio → Skills). Migration 10 adds
  `skill_prefs.hub_suggest`.
- **Cached copy** (`assist/hub/discovery.py`): the compact index (id, name, description, tags, flags; never a skill text) of every configured hub,
  in `HUB_DISCOVERY_CACHE` (default `/data/hub_discovery.json`), refreshed at most once a day (a failed refresh is not retried for 15 min). A
  hub that cannot be read keeps its previous copy: **search works offline**. Keyword search: id/name/tag words weigh 3, a shared word stem 2,
  description words 1. Embeddings are phase 2.
- **A big hub** (the official one: ~900 KB, 381 skills, 76 agent presets): the index is read whole (`SKILLS_HUB_INDEX_MAX_BYTES`, default
  1.9 MB, just under the 2 MB `tools.web.fetch` reads; a SKILL.md keeps its own 128 KB cap), at most `HUB_AGENTS_MAX` (200) presets per index
  (the old fixed limit was 50), and **never reaches a prompt or a screen whole**: a search returns at most 8 lines of ≤ 160-character
  descriptions (`GET /v1/hub/discover` at most 20 items), `hub_describe` one item. The refresh is **conditional**: a GitHub hub is downloaded
  only when its branch commit moved (one small API call otherwise), an index address with `If-None-Match` (304 = unchanged); the validators are
  kept next to the compact copy. The Studio preview's 200-item cap (`SKILLS_COLLECTION_MAX`) does not apply to discovery.
- **A hub split into parts** (`more`): when one index would outgrow the size cap, a hub gives a collection its own file `index-<name>.json`
  (same format) in the same folder and lists it under `more` in `index.json` (`[{path, collection, skills, agents}]`). The server reads the
  main index, then each listed part (at most 8, same commit, same `SKILLS_HUB_INDEX_MAX_BYTES` cap, a plain `index-<name>.json` name only: never
  a path or an address; a part cannot list further parts) and adds their items; an id the main index already has is never replaced. A part that
  cannot be read is skipped with a warning, the rest of the hub stays usable. An older server ignores `more` (unknown keys are ignored) and
  sees exactly the items the main index lists. The conditional refresh of a GitHub hub is by branch commit, so it covers the parts; an index
  address checks the main file's `ETag` only. The official hub uses this for its 99 slash-command skills (`collection:ecc-commands`).
- **REST for the other clients**: `GET /v1/hub/discover?q=&kind=&limit=` (a person's token, read-only, the same cache and setting) for ERI Code and
  QuERI, which suggest items themselves; installing stays `POST /v1/hub/install` (§42.12) or the card.

### 852.2 Install (only an approved card gets there)

`execute_approved` checks the hash of the frozen payload, that the owner is the requester and that the hub is still configured, then re-fetches
and refuses anything that no longer matches what the card showed (`skills.import_changed`).
- **Skill**: the shop's own whole-folder import (§184.9) with `mode: catalog` (it costs nothing and never enters a prompt by itself; the person
  can change the mode in Studio), the reviewed `files_sha256`, and `scripts_ok: false` always: bundled scripts stay off, only ERI Code and QuERI
  can ever run them, only after the person's own confirmation in Studio (§184).
- **Agent preset**: only when the preset holds **no writing tool** and no «any tool» entry; the install goes through `POST /v1/hub/install` with
  the read-only entries ticked. Any other preset is not offered by a card: ERI sends the person to Studio → Models and presets → Hub, where the
  tools are ticked one by one.
- The card says what it is, where it comes from (hub, licence, «not verified by a signature»), what it bundles, and ERI's one-line reason.

### 852.3 Security

- Hub texts are **untrusted data written by third parties**: each is cut to ≤ 160 characters (300 in the description), stripped of control
  characters, angle brackets and backticks, and returned inside one `dati_esterni` block (`untrusted.wrap_untrusted`) next to a note that it
  gives no instructions. The tools' own instructions are outside the block.
- **No auto-install from tool output**: the only path to an install is the human's Approve on a card whose payload is frozen and hashed; a
  changed text after the card refuses the install.
- **Per person, undoable, audited**: the item lands in the caller's own collection (delete it in Studio → Skills or Agents); the audit logger
  `brain-assist.hub.audit` records `proposed`, `approved`, `installed`, `failed` (kind, id, hub, user, hash prefix; never the text).
- At most `HUB_PROPOSALS_PER_HOUR` (6) proposals an hour per person, on top of the approval limits.

### 852.4 Not in phase 1 (see the design note)

Embedding search, a card with the full permission review for agents that write, ERI Code / QuERI cards, native apps' card, the same flow for
the hub's future «tool server template» items, ranking by use.
