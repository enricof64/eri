## 42. ERI Skills, and «Modalità ADHD / focus» on by default (2026-10-13, branch `feat/eri-skills`)

> **Superseded in part by §831 (2026-12-02): «Modalità ADHD / focus» is opt-in now** (off by default, chosen per person, existing people kept on). The text below describes the original default.

ERI gets **skills**: text-only guidance, in the Agent Skills format (`SKILL.md`: front
matter with `name` and `description`, then Markdown), that changes how ERI works for one
person. The first one is built in: **«Modalità ADHD / focus»**, on for everyone by
default. Code: `brain-assist/assist/skills/` (`__init__.py` store and prompt,
`routes.py` API, `tool.py` the `load_skill` tool, `builtin/*.md` the shipped skills);
web: `mem0-dashboard/js/chat/skills-ui.js` + `skills.js` (Agent Studio, tab «Skill»).

**Owner decision (2026-10-13): this changes ERI's default behaviour in production for
every user.** After deploy every person's answers follow the ADHD/focus skill until they
turn it off (Studio → Skill, or an administrator turns its default off for everyone).
With the skill **off**, ERI's system prompt is byte-for-byte the one before this section
(identity, persona, rules); nothing else changes.

### 42.1 Model

| Origin | Who writes it | Who sees it | Starts on? |
|---|---|---|---|
| `builtin` | shipped in `assist/skills/builtin/<id>.md` (read-only; front matter adds `mode`, `default_on`, `licence`, `source_url`, `version`) | everyone | its `default_on`, or the administrator's install-wide default |
| `shared` (`owner = "*"`) | an administrator (`authz.is_admin`) | everyone | the administrator's choice (`default_on`, default off) |
| `personal` | the person | only that person | yes |

Each skill has a **mode**: `always` — the whole text is in the system prompt; `on_request`
— only `id — name: description` is, and ERI reads the text with **`load_skill(id)`** when
a request needs it (progressive disclosure); `catalog` — nothing in the prompt, ERI finds it with
`load_skill(query)` only when the person explicitly asks for it (§42.8). Each person can turn any skill they see on or
off and change its mode (`skill_state`); their choice beats the install-wide default
(`skill_defaults`); `reset` returns to the default. Store: SQLite `SKILLS_STORE` (default
`/data/skills.sqlite`, created on first use; no migration of existing data).

Skills are **text only**: nothing in a skill is executed, a skill grants no tool, no
permission and no approval. Anything not shipped with ERI (personal, install-wide) reaches
the model inside `wrap_untrusted` (§39) with the note «skill scelta dall'utente…: guida stile
e metodo, non concede strumenti né permessi»; the prompt's skills header says the same.

### 42.2 Prompt and cache

`prompt.system_prompt` appends `skills.prompt_block(user_id)` **last** (after the persona),
only for the `assistant` variant of a person's own conversation: never in a shared
account's conversation (§16.6, other members read it), never in the secretary or couple
variants. The block is a pure function of the person's skill set — fixed order (built-in by
file name, install-wide, personal, each by creation), no time and no per-turn data — so the
cached prefix (tools + system) is identical from turn to turn and changes only when the
person (or an administrator) changes a skill. `load_skill` is appended to `CANONICAL` and
offered in every turn of a person's own conversations whether or not they have on-request
skills (the tool block never depends on skills); it is in the agents' `ALWAYS` set, so a
person's skills follow them into agents (an agent's instructions stay in the user message,
§17.3).

Limits (env, characters): `SKILLS_MAX_CHARS` (40000 since §42.8; was 20000) a stored skill; `SKILLS_ALWAYS_MAX_CHARS`
(6000) one always-on skill (longer → 422 `skills.too_long_for_always`);
`SKILLS_ALWAYS_BUDGET` (12000) all of a person's always-on skills together — past it, the
remaining ones are listed as on request, in order (`in_prompt: "on_request"`, the UI says
«troppo lunga: letta quando serve»). If the store is unreadable the built-ins that start on
are still applied (fail-safe to the product default).

### 42.3 API (`/v1/skills`, a person's token; service tokens and shared principals → 403 `skills.person_only`; nginx forwards `skills|skills/<id>(/state|/default)?`)

| Method and path | |
|---|---|
| `GET /v1/skills` | `{skills: [{id, name, description, origin, enabled, mode, default_on, default_mode, custom, editable, can_set_default, chars, sha256, source: {url, licence, version}, updated_at, in_prompt: "always"\|"on_request"\|null}], can_manage, limits, modes}` |
| `GET /v1/skills/{id}` | the same entry + `body`; 404 for a skill the caller cannot see |
| `POST /v1/skills` `{name, description?, body, mode?, shared?, default_on?}` | 201; `shared` (install-wide) administrators only (403 `skills.admin_only`) |
| `PATCH /v1/skills/{id}` `{name?, description?, body?, mode?}` | the owner (install-wide: an administrator); built-in → 403 `skills.builtin` |
| `DELETE /v1/skills/{id}` | same rules; 204 |
| `PUT /v1/skills/{id}/state` `{enabled?, mode?, reset?}` | the caller's own choice for any skill they see |
| `PUT /v1/skills/{id}/default` `{default_on?, mode?}` | administrators: the install-wide default of a built-in or install-wide skill |

Another person's personal skill is a 404 everywhere (API and `load_skill`).

### 42.4 «Modalità ADHD / focus» (`builtin/adhd-focus.md`)

`mode: always`, `default_on: true`. ERI's own Italian adaptation of the behaviours of
[ayghri/i-have-adhd](https://github.com/ayghri/i-have-adhd) (MIT, © 2026 Ayoub Ghriss —
notice in `builtin/NOTICE`), extended with ERI's tools. Answers lead with the next action;
multi-step work as at most five small numbered steps (spoken answers: only the first step);
big or stuck tasks get a two-minute first step; state restated across turns; concrete time
estimates and a word about close deadlines, offering (never creating unasked) a timer, task
or reminder with the existing tools; one thing at a time; wins made visible; errors and
delays stated without blame; timed check-ins / body doubling only when the person asks
(then with a timer); full explanations when asked; risky actions still confirmed. No new
background notification exists: everything goes through the tools the person already has.

### 42.5 UI

Web: Agent Studio → tab **«Skill»** (also from the chat's account menu → «Skill»): ERI's
skills, the installation's, mine; per skill «Attiva», «Modalità» (Sempre attiva / Su
richiesta), where it is in the prompt, licence, «Predefinita» (reset), read or edit, delete;
«Nuova skill» (name, description, mode, text; administrators: «Per tutta l'installazione»
and «Attiva per tutti di default»); «Importa da URL» (§42.7). Android: Profili → **«Skill di
ERI»** (`ui/profile/SkillsSettingsCard.kt`, `SkillsApi`): every skill of the active profile
with an on/off switch and «Sempre attiva» / «Su richiesta»; writing and importing stay on
the web.

### 42.6 Not in this PR

Nothing of the plan is left; future ideas: per-agent skills, skills shared inside a shared
account, scheduled update checks (today updates are manual by design).

### 42.7 Import from a URL (2026-10-13, branch `feat/eri-skills-import`)

`assist/skills/importer.py`. Accepted addresses:

| URL | Where the `SKILL.md` is looked for | Licence |
|---|---|---|
| `https://github.com/<o>/<r>` | `raw.githubusercontent.com/<o>/<r>/HEAD/SKILL.md`, then `…/skills/<r>/SKILL.md` | the repository's `LICENSE` / `LICENSE.md` / `LICENSE.txt` / `COPYING` (first line) |
| `…/tree/<ref>/<dir>` | `<ref>/<dir>/SKILL.md` | same, at `<ref>` |
| `…/blob/<ref>/<file>` | that file | same |
| `raw.githubusercontent.com/<o>/<r>/<ref>/<path>` | that file | same |
| any other `https://` URL | that file | the front matter's `license` |

- Fetched by the server with `tools.web.fetch` — the `read_url` SSRF guard (public addresses
  only, every redirect re-vetted, one deadline) — and refused above `SKILLS_IMPORT_MAX_BYTES`
  (131072) or `SKILLS_MAX_CHARS`; HTML pages and non-UTF-8 files are refused.
- **Only the `SKILL.md` and the licence file are downloaded.** Scripts, references and
  assets a skill bundles are never fetched, never run; `allowed-tools` is ignored. The
  preview flags these (`notes`: `scripts_ignored`, `allowed_tools_ignored`, `no_licence`).
- `POST /v1/skills/import/preview {url}` → `{url, source_url, ref, name, description, body,
  chars, sha256, licence, licence_from: file|front_matter|null, version, fits_always, notes}`;
  nothing stored. Errors: 422 `skills.import_url` (not https), `skills.import_blocked`
  (SSRF guard), `skills.import_not_markdown`, `skills.import_not_text`, `skills.import_empty`;
  413 `skills.import_too_large`; 404 `skills.import_not_found`; 502 `skills.import_fetch`.
- `POST /v1/skills/import {url, sha256, mode?, enabled?, shared?, default_on?}` → 201: the
  server fetches again and stores **only the text the person reviewed** (same body sha256;
  otherwise 409 `skills.import_changed`). Recorded: `source_url` (the raw file), `licence`,
  `version` (front matter `version`, else the git ref), `sha256`. A personal import starts
  **off** unless `enabled: true`; `shared` is for administrators (with `default_on`).
- `POST /v1/skills/{id}/update {apply?, sha256?}`, owner (install-wide: administrator):
  without `apply` → `{changed, current_sha256, …preview}`; with `apply` and the reviewed
  `sha256` → the new text, name, description, licence, version. Manual only: nothing is
  updated in the background. A skill without a source → 422 `skills.no_source`.

Web: Studio → Skill → «Importa da URL»: address → «Anteprima» (name, description, licence or
a warning, version, sha256, source, notes, the whole text) → mode, «Attivala subito»,
(administrators) install-wide → «Aggiungi skill». An imported skill's page has «Controlla
aggiornamenti» → the new text → «Aggiorna a questo testo».

### 42.8 «Catalogo»: skills installed but not in the prompt (2026-10-14, branch `feat/skill-catalog`)

A third **mode**, `catalog`, sits next to `always` and `on_request`. A skill in the catalog is
installed and on, but **nothing about it is in the system prompt**: not its text, not its name.
The person uses it by asking for it explicitly in chat («usa la skill brainstorming»).
Then ERI finds it, reads it, and follows it for the rest of that conversation. A
catalog costs no tokens until a skill is used, so hundreds of skills can be installed.

- **Prompt.** When the person has at least one enabled catalog skill, `prompt_block` ends with
  one fixed line, `HEAD_CATALOG`. It carries no names and no count, so the cached prefix does not
  change as the catalog grows or shrinks. It changes only when the catalog goes from empty to not
  empty, or back. With no catalog, the prompt is byte for byte what it was before.
- **`load_skill`** now takes either `id` (as before) or `query`, which is a name or keywords. One
  tool and one fixed schema serve every person, so the tool block never depends on skills.
  - `search()` ranks the person's enabled skills. An exact id or name (accents folded) counts as
    exact. Otherwise each query word found in the name or id scores 3, each word found in the
    description scores 1, and the query appearing inside the name adds 5.
  - One clear hit is loaded at once. A hit is clear when it is exact, when it is the only one, or
    when it scores at least 3 and at least twice the runner-up.
  - Several close hits come back as a list, and ERI picks one or asks the person.
  - A skill that matches but is installed and off is named, with where to turn it on (Studio →
    Skill). Its text is not loaded.
  - An empty query lists the catalog, up to 40 entries.
  - Another person's skills are never found.
- **For the rest of the conversation.** Two mechanisms keep a loaded skill:
  - The orchestrator keeps the result of a `load_skill` call **whole** in the session history.
    Other tool results are cut to 300 characters. The result stays where it was, so the cached
    prefix does not move.
  - The turn's assistant message records `meta.skills = [ids]`. When the context is rebuilt from
    the archive (restart, another device), `history.context_messages` replays a `load_skill` call
    and its result with the skill's **current** text. The call ids are derived from the message
    id, so a rebuilt context has the same bytes every time. A skill the person has since turned
    off or deleted is not replayed.

  Like any history, a loaded skill eventually leaves the window (turn limit, §34 condensation).
  If that happens, ERI loads it again when the person asks.
- **Store.** Migration 2 adds `skills.collection`, the label of the repository a skill was
  imported with (§42.8.1). Listings and the prompt read every column except the body, plus
  `length(body)`. Bodies are read one at a time, when needed (`with_body`). A person's catalog
  may hold hundreds of skills, and every turn computes the prompt block.
- **Limits.** `SKILLS_MAX_CHARS` is now **40000** (it was 20000). Real skills such as
  superpowers' `executing-plans`, `diagram-design` and `understand` are 20–30k characters, and
  a catalog or on-request skill costs tokens only when it is read. `always` still has its own
  6000 cap and its budget. `SKILLS_MAX_PER_PERSON` (default 1000) caps the skills one owner can
  have.
- **API.** `GET /v1/skills` entries gain `collection`, and `in_prompt` gains the value
  `"catalog"`. `limits` gains `collection` and `per_person`. `modes` is
  `["always","on_request","catalog"]`, and `PUT …/state {mode:"catalog"}` works for any skill.
- `POST /v1/skills/bulk {ids?, collection?, enabled?, mode?, reset?, delete?}` applies one
  choice to many skills: listed ids, or every skill of a collection the caller sees. `delete`
  removes only the skills the caller may delete; the others come back in `skipped`
  (`skills.not_editable`). It returns `{done, skipped}`. A collection the caller cannot see gives
  404.

#### 42.8.1 Import a whole repository as a catalog

`assist/skills/collection.py`. It accepts `https://github.com/<o>/<r>[/tree/<ref>/<folder>]` or a
hub index (§42.9).

1. **Pin.** `GET api.github.com/repos/<o>/<r>/commits/<ref>` with `Accept:
   application/vnd.github.sha` returns the commit. Everything that follows is read at that
   commit.
2. **Find.** The folder's tree is read (`git/trees/<commit>:<folder>`).
   - A folder with its own `SKILL.md` is that single skill.
   - A folder with a `skills/` subfolder means that subfolder. This is the usual layout; mirrors
     under `plugins/` or `.cursor/` are left out.
   - Then the recursive tree is read, and `SKILL.md` files 2–4 path parts deep are kept. Hidden
     folders and `node_modules` are skipped.
   - If the recursive listing is too big (over 2 MB, or `truncated`), the importer falls back to
     one level, `<sub>/SKILL.md`, checked on download (404s are left out). sickn33's 2,589 skills
     take this path.
   - Each import takes at most `SKILLS_COLLECTION_MAX` skills (default 200), sorted by depth and
     then path. Past that the preview reports `truncated` and `found`. The optional `filter`
     (words that must all appear in the path, or in a hub item's id, name or tags) browses a
     large collection one piece at a time.
3. **Download.** For each skill, only `SKILL.md` and the repository's licence file are
   downloaded (raw, through the same SSRF guard as §42.7, 6 at a time). Scripts, references and
   assets are never fetched and never run.
4. **Review summary** (`POST /v1/skills/collection/preview {url, filter?}`). Nothing is stored.
   - The response is `{kind: "skills"|"hub", repo, ref, commit, folder, collection, licence,
     found, listed_exactly, truncated, max, skills: [...], selected, tokens_selected}`.
   - Each skill is `{path, name, description, chars, tokens (≈chars/4), sha256, licence,
     licence_from: front_matter|file|index, version, notes, error, selected, excerpt (600
     chars), installed (id of the same source already installed)}`.
   - `notes`: `allowed_tools_ignored`, `scripts_ignored`, `references_not_fetched`,
     `risk_offensive` (front matter `risk: offensive`), `licence_noncommercial`,
     `licence_copyleft`, `no_licence`, `hidden_chars` (zero-width, bidi or NUL characters),
     `shell_pipe` (`curl … | sh`), `duplicate` (a name seen earlier in the list), and
     `hub_sha_mismatch` (§42.9).
   - The skills flagged `risk_offensive`, `licence_noncommercial`, `hidden_chars`, `shell_pipe`,
     `duplicate` or `hub_sha_mismatch` start **unticked**, as do skills with an error and skills
     already installed. The person can still tick them.
   - `error` is `skills.import_too_large` (over `SKILLS_MAX_CHARS`), `skills.import_empty`, or a
     fetch error.
5. **Import** (`POST /v1/skills/collection {url, commit, folder, kind, items: [{path, sha256}],
   mode?, enabled?, shared?, default_on?}`, 201). It returns `{collection, commit, mode,
   imported: [{id, name, path, chars, mode}], skipped: [{path, reason}]}`.
   - The server downloads the ticked paths again **at the reviewed commit** and stores only the
     skills whose body has the reviewed sha256. A changed one is skipped with
     `skills.import_changed`.
   - A skill already installed from the same source is skipped (`skills.already_installed`), and
     so is one too long for `always`.
   - `mode` defaults to `catalog`. For a hub, each skill takes the mode its index suggests.
     `enabled` defaults to **true**, because a catalog costs nothing until asked for. `shared` is
     for administrators.
   - What is recorded: `source_url` is the raw file **at the branch the person gave** (HEAD by
     default), so the manual «Controlla aggiornamenti» of §42.7 follows the branch. `version` is
     the front matter `version`, otherwise the first 12 characters of the commit. Also recorded
     are `licence` (front matter, otherwise the repository's licence file) and `collection`
     (`github.com/<o>/<r>/<folder>`).
   - Errors: 422 `skills.collection_url`, `skills.collection_commit`, `skills.collection_folder`
     (not the preview's), `skills.collection_path`, `skills.collection_empty`,
     `skills.collection_too_many`, `skills.too_many`, `skills.hub_index`,
     `skills.hub_index_version`. 502 `skills.collection_rate_limited`.
- **GitHub API.** The importer calls it without credentials: 60 requests an hour per address,
  and a preview makes 2–4 calls. `SKILLS_GITHUB_TOKEN`, if set, is sent **only** to
  GitHub hosts: `api.github.com` and `raw.githubusercontent.com`. This is how a private hub is read.
  The token is never sent along a redirect to another host (`web.fetch` keeps extra headers on the first host), and it never appears in logs or error messages. nginx needs no change: `skills/collection(/preview)?` and `skills/bulk`
  already match `skills/[a-z0-9-]+(/preview)?`.

#### 42.8.2 UI

**Web (Studio → Skill).**

- Every skill offers a third «Modalità», **«Catalogo»**. Its state reads «nel catalogo: su tua
  richiesta».
- A **search box** («Cerca tra N skill») filters as you type, over name, description, id and
  collection, with accents folded. It hides rows in place rather than redrawing, so the focus
  stays.
- «Le mie skill» lists the skills that came on their own, then **one section per imported
  collection**. Each section shows «X attive su N» and three bulk actions: «Attiva tutte»,
  «Spegni tutte» and «Elimina raccolta» (`/v1/skills/bulk`; delete asks first).
- **«Importa una raccolta»** opens a form:
  1. The person enters an address (repository, folder, or `index.json`) and an optional filter,
     then presses «Anteprima».
  2. The review lists one row per skill: a tick box, name, badges for the notes, description,
     ≈tokens, licence, version, path, and an expandable excerpt. Hub entries also show the
     suggested mode and targets. Flagged skills start unticked; installed and failed ones
     cannot be ticked.
  3. «Spunta tutte» and «Nessuna» act on the whole list. A running line shows how many skills
     are ticked and their tokens.
  4. The person picks a mode: «Catalogo» (default), or «Su richiesta». For a hub, the default
     is «quella consigliata dall'hub».
  5. «Attivala subito» is ticked by default. Administrators also get the install-wide choice.
  6. «Aggiungi N skill» imports them. The result shows what was added and why anything was
     skipped.

  Pure helpers live in `js/chat/skills.js` (`matches`, `byCollection`, `collectionBody`,
  `tickedTokens`; node tests).

**Android.**

- ERI Chat → Studio → **Skill** (`StudioSkillsUi.kt`):
  - Each skill gets a third chip, «Catalogo».
  - A `BrainSearchField` appears above five skills (`SkillEntry.matches`, accents folded).
  - Each collection gets a header with «X attive su N» and «Attiva tutte» / «Spegni tutte»
    (`SkillsApi.setCollection` → `/v1/skills/bulk`).
- The ERI Brain profile card «Skill di ERI» gains the «Catalogo» chip.
- Importing stays on the web.

### 42.9 Hub index: the format of a skills and agents hub (`second-brain-hub/index`, version 1)

The public hub `enricof64/eri-hub` publishes ready-to-install skills and agent
presets through one file, **`index.json`**. ERI reads it in two cases:

- **A GitHub repository or folder** with an `index.json` at its top. The commit is pinned as in
  §42.8.1, and everything that follows is read **at that commit**: the index and each
  `SKILL.md` it points to.
- **The `https://…/*.json` address of an index.** Nothing is pinned here. The per-skill sha256
  check still protects the review.

The index replaces the tree walk, and the review shows the publisher's data next to what ERI
computes itself. The hub repository holds the authoritative JSON Schemas (`schema/index.schema.json`,
`skill-meta`, `agent-meta`, `agent`). What ERI reads:

```json
{
  "format": "second-brain-hub/index", "version": 1, "repo": "enricof64/eri-hub",
  "skills": [{
    "id": "adhd-focus", "name": "Modalità ADHD / focus", "description": "…",
    "mode": "always", "lang": "it", "version": "1", "licence": "MIT",
    "source": {"kind": "adapted", "upstream": "https://github.com/ayghri/i-have-adhd",
               "upstream_licence": "MIT", "changes": "…", "upstream_ref": "…", "note": "…"},
    "authors": ["…"], "tags": ["focus", "adhd"], "chars": 1409, "tokens": 353,
    "sha256": "ac0c3f…", "path": "skills/adhd-focus/SKILL.md", "notice": "skills/adhd-focus/NOTICE"
  }],
  "agents": [{
    "id": "docs-expert", "name": "…", "emoji": "📚", "description": "…", "lang": "it", "version": "1",
    "licence": "MIT", "source": {"kind": "original"}, "authors": ["…"], "tags": ["…"],
    "sha256": "<of agent.json bytes>", "path": "agents/docs-expert/agent.json",
    "requires": {"eri_tools": ["ask_brain"], "tool_servers": [{"template": "…", "slug": "…", "protocol": "…",
                 "self_hosted": true, "note": "…"}], "connectors": [], "device": false}
  }]
}
```

| Key | What ERI does with it |
|---|---|
| `format`, `version` | must be `"second-brain-hub/index"` and `1`. Another format gives 422 `skills.hub_index`; another version gives 422 `skills.hub_index_version`. A breaking change bumps `version`; new keys do not |
| `repo` | shown as the hub's name and linked as `https://github.com/<repo>` (`name` / `homepage` win when present) |
| `skills[].id` | must match `^[a-z0-9][a-z0-9._-]{0,62}$` and be unique in the index. It is the key of the import request (`items[].path`) |
| `skills[].path` (or `url`); `languages`, `variants` (§42.9.1) | `path` is relative to the index, with no leading `/` and no `..`; an absolute `https://` `url` is also accepted. The file is a normal `SKILL.md` (front matter `name`, `description`, `license`, `version`, `mode`, then the body). Entries with a bad id, a duplicate id or an unsafe path are dropped |
| `skills[].sha256` | hex SHA-256 of the **body** as ERI computes it: `skills.sha256(parse_skill_md(text)[1])`, i.e. UTF-8 of the text after the front matter, `\r\n`→`\n`, stripped. A mismatch adds `hub_sha_mismatch` and unticks the skill. The import then stores only the reviewed sha256 (§42.8.1). The hub's own `adhd-focus` matches ERI's built-in byte for byte (checked) |
| `skills[].mode` | the suggested mode (`always` \| `on_request` \| `catalog`, default `catalog`). It is used when the person leaves «Modalità» on «quella consigliata». `always` is still refused above 6000 characters |
| `skills[].licence` | recorded as the skill's licence, unless the SKILL.md front matter has its own `license` |
| `skills[].source` | `{kind, upstream, upstream_licence, …}`. Shown in the review (`source_kind`, `upstream`, `upstream_licence`); a plain string is read as `upstream` |
| `skills[].version` | shown, and recorded as the version |
| `skills[].tokens` | the publisher's estimate, shown as `declared_tokens` next to ERI's own ≈chars/4 |
| `skills[].tags` | shown, and matched by the preview's `filter` together with `id` and `name` |
| `skills[].lang`, `authors` | shown |
| `skills[].targets` | optional, `["chat"]` / `["code"]` (default both). Shown only: ERI Code receives every enabled personal skill (§42.10) |
| `skills[].chars`, `name`, `description`, `notice` | informative. ERI uses the SKILL.md front matter and its own count; the NOTICE file stays in the hub |
| `agents[]` | reviewed in the preview and installed one by one (§42.9.2) |

Every file must be plain text of at most `SKILLS_IMPORT_MAX_BYTES` (128 KiB), with a body of at
most `SKILLS_MAX_CHARS` (40000 characters). Nothing is ever executed. The index is read again on
every preview and every import.

Agents from the hub are installed by §42.9.2.

#### 42.9.1 Languages: `variants` (2026-10-14, branch `feat/hub-variants`)

A hub item, skill or agent, can ship one text per language:

- `languages`: its languages, the first being the base one.
- `multilingual`: informative only.
- `variants: {<lang>: {path, sha256, name?, description?}}`.

Language codes are normalised as in §17.8 (`en-GB` → `en`). Entries with an unsafe path are dropped, and at most 12 are read.

The preview and the import take the person's **`lang`**; the web sends its UI language. ERI chooses a variant with §17.8's rule: the person's language, else English, else the item's first language. With no `lang`, it uses the first language.

**For a skill**, the chosen variant's `path` and `sha256` replace the item's own, and so do its `name` and `description` in the review. The review shows `lang` (the chosen language) and `languages`. Then:

- The import must send the same `lang` as the preview. Otherwise the text it fetches is a different one, and the skill is skipped as `skills.import_changed`.
- `source_url` records the variant's file, so «Controlla aggiornamenti» follows that language.
- A variant whose sha256 does not match gets `hub_sha_mismatch`, so it is unticked.

**Descriptions.** For a hub skill, the description shown and stored is the index's: the variant's description, else the item's. The publisher's one line wins over a SKILL.md front matter. The front-matter parser (`parse_skill_md`) also reads YAML block scalars: folded `>` and literal `|`, with `-`/`+` chomping. Eleven ponytail and caveman skills use them for `description`.

#### 42.9.2 Installing hub agents (2026-10-14, branch `feat/hub-variants`)

Agents are built in the format §17.8 installs:

- the base file is the item's `path` (`agent.json`);
- `lang` is the first entry of `languages`;
- `i18n` holds one object per other language, from that variant's file (`i18n/<lang>.json`).

Every file is checked against its sha256. For agents the hash covers the file's **bytes** as served, not a parsed body.

- **Review.** For a hub index, the collection preview returns `hub.agent_list`, up to 20 agents. Each entry has:
  - `{id, name, emoji, description, lang, languages, version, licence, sha256}`, with name and description in the chosen language;
  - `instructions`, `starters` and `tools` from the installed format;
  - `requires`, typed as `{eri_tools, tool_servers: [{template, slug, protocol, self_hosted, note}], connectors, device}`;
  - `missing_tools`: the `eri_tools` this person does not have;
  - `error`, for example `agents.hub_sha_mismatch`, `agents.hub_no_sha` or `agents.hub_not_found`.
- **`POST /v1/agents/hub/install {url, commit?, id, sha256, lang?, owner?}`** (201) reads the index again at the reviewed commit. If the agent's `sha256` is no longer the reviewed one, the call fails with 409 `agents.hub_changed`. Otherwise the server:
  - downloads the files again and checks them (409 `agents.hub_sha_mismatch`);
  - installs the agent with `studio.import_preset` in the caller's language. As with any preset, it is private, and literal tools the caller lacks are dropped into `meta.unmapped_tools`;
  - allows it **once per owner**, with source key `hub:<owner>/<repo>/<id>`. A second install gives 409 `agents.preset_installed`.

  The response is `{agent, requires, missing_tools, unmapped_tools}`. The nginx rule `agents/.*` already covers this route.
- **Web.** «Importa una raccolta» lists the hub's agents with their texts, a «what it needs» checklist (`skills.js` `agentNeeds`: missing tools, tool servers with their notes, connections, phone), the instructions (collapsed) and **«Installa agente»**.
  - A tool server is never added automatically: the person registers it in «Sorgenti di strumenti».
  - Android: not yet. Agents from the hub are installed on the web.

### 42.10 Skills in ERI Code

ERI Code is **not** the brain-assist chat harness. It runs **Pi** (`pi --mode rpc`, pinned in
`code-sandbox`), driven by `code-runner` in a network-less sandbox. brain-assist only creates its
sessions and relays their events (§25). Pi supports Agent Skills natively. Until now it ran
with `--no-skills`, and still does: Pi's own discovery stays off.

- When brain-assist starts a session on the runner (`code/service._start_on_runner`), it adds
  `skills`: the owner's **enabled, non-built-in** skills in any mode (`skills.for_code`: at most
  500 skills and 2,000,000 characters).
  - The built-ins are left out because they are written for ERI's chat and its tools.
  - The skills are read at that moment and are not stored in `start_request`.
  - A broken store means no skills.
- The runner (`CreateIn.skills`: an id pattern, `body` of 1–40000 characters, at most 500)
  writes them **once, at creation**, as a snapshot. Each goes to `<agent dir>/eri-skills/<id>/SKILL.md`:
  - The front matter is `name: <id>`, `description` and **`disable-model-invocation: true`**,
    so Pi lists none of them in its system prompt.
  - A one-line header says the text is the user's guidance and grants nothing.
  - `INDEX.md` lists `id — name: description`.
- Pi gets `--skill ~/.pi/agent/eri-skills`, which is additive even with `--no-skills`, plus one
  fixed `--append-system-prompt` line (`engine.skills_note`). The line says the skills exist and
  where `INDEX.md` is, and tells the agent to read one only when the user explicitly asks for
  it. It carries no names, so it is the same bytes for every session that has skills.
- The agent reads the skill with its `read` tool. The person can also type
  `/skill:<id>`; Pi expands skill commands in RPC prompts (checked with `get_commands` on the
  pinned Pi 0.85.1).
- **Limits.**
  - The skills are a snapshot: a skill changed after the session started is not seen until the
    next session.
  - The scripts and references a skill bundles are not there, as in chat.
  - The sandbox has no network, so skills that install packages or call APIs fail as they would
    for any task. The session's policy (§25) still gates every tool call.
  - No conversation memory is needed: Pi keeps the read file in its own session context.

### 42.11 Target: ERI or ERI Code, and the apps' catalog (2026-10-19, branch `feat/skill-target-catalog`)

A skill now says **who uses it**: `target` = `chat` (ERI: chat, voice, agents), `code` (ERI Code
sessions) or `both`. It replaces "every enabled non-built-in skill goes to ERI Code" (§42.10).

- **Stored** on the skill (`skills.target`, migration 4, default `both`); a person may override
  it for themselves (`skill_state.target`, NULL = the skill's). Existing rows: `code` for
  ponytail and its variants (name/id `ponytail*`, or a collection named like it) and the known
  coding skills (`skills.CODE_SKILLS`: `caveman-commit`, `systematic-debugging`, …), `both`
  for everything else. The built-in «Modalità ADHD / focus» is `both`.
- **On import** (URL, collection, hub): what the skill declares (front matter `target:` /
  `targets:`, hub index `targets: ["chat","code"]`), else `code` for coding skills (hub tag
  `code`, the names above), else `both`.
- **Who reads what.**
  - The chat prompt (`prompt_block`), `load_skill` and the replay of loaded skills use only
    `chat`/`both` skills (`entries_in(…, target="chat")`, `entries_for`).
  - ERI Code (`for_code`) gets only `code`/`both` skills, **built-ins included**, each with
    its `mode`. The runner (`SkillSpec.mode`, default `catalog` for older brain-assist):
    `catalog` → hidden as in §42.10; `on_request` → listed by Pi (no
    `disable-model-invocation`), used when relevant; `always` → also written in full to
    `eri-skills/ALWAYS.md`, appended to Pi's system prompt (`--append-system-prompt <path>`;
    Pi reads a path's contents), within the chat's caps (`SKILLS_ALWAYS_MAX_CHARS`,
    `SKILLS_ALWAYS_BUDGET`; the rest drop to `on_request`).
- **API.**
  - Every skill view carries `target`, `default_target`, `custom_target`; `GET /v1/skills` adds
    `targets`; `in_prompt` is about the chat prompt.
  - `POST /v1/skills`, `PATCH /v1/skills/{id}`, `POST /v1/skills/import`: `target?` (422
    `skills.target`).
  - `PUT /v1/skills/{id}/state`: `target?` (`reset` clears it too), and `where` (`chat`|`code`)
    with `enabled`: on/off for that side only, the other kept (on in chat for a `code` skill →
    `both`; off in code for a `both` skill → `chat`). 422 `skills.where`.
  - `GET /v1/skills/catalog?target=chat|code&lang=`: `{skills: [{id, hub_id, name,
    description, origin, installed, enabled, mode, target, chars, collection}], hub:
    {configured, name, error, count}, targets}`. Every skill the caller sees (installed), then
    the skills of the install's hub (`SKILLS_HUB_URL`, a §42.9 index, read at most every ten
    minutes) not installed yet (`id: null`, `origin: "hub"`; a hub skill with a built-in's id
    is not repeated). With `target`, only the skills that reach that side. A hub that cannot be
    read gives `hub.error` (the installed ones are still listed).
  - `POST /v1/skills/catalog/install` `{hub_id, where?, lang?}` → 201: one tap. The caller's own
    copy of the hub skill, its text checked against the index's sha256 (409
    `skills.import_changed` otherwise), mode = the hub's when `always`/`on_request` (and it
    fits), else `on_request`; then turned on (for `where` as with `/state`). Already installed
    (same source): only turned on. 404 `skills.no_hub` without `SKILLS_HUB_URL`.
  - nginx forwards `skills/<id>/install` as well.
- **Android** (Profili → «Skill di ERI»): the catalog, with «ERI» | «ERI Code» chips; one
  switch per skill (a hub skill is installed by the same tap), the active ones first; when on:
  «Sempre attiva», «Su richiesta», «Solo se la nomino» (the `catalog` mode, renamed in both UIs
  so it is not mistaken for the catalog) and «Anche in ERI Code» / «Anche in ERI». Without
  skills: a short pointer to the web import.
- **Web** (Studio → Skill): a «Per» select on each skill (ERI, ERI Code, both) and in the form,
  and a «Mostra» filter (all, ERI, ERI Code).
- **Env.** `SKILLS_HUB_URL` (empty = no hub in the catalog); a private hub needs
  `SKILLS_GITHUB_TOKEN`.

### 42.12 One hub, with consent (2026-10-25, branch `feat/hub-27-mvp`)

The first step of the agents and skills hub (design: ticket #27). One catalogue merges the
**bundled** presets (the agents shipped in the image, §17.7, and the built-in skills) with the
configured hubs (§42.9 indexes): `SKILLS_HUB_URL` and, new, `HUB_EXTRA_URLS`. Before anything is
installed the person sees what it can do and ticks what it may use. Nothing in the hub ever runs:
an agent is still a preset (instructions and an allowlist), a skill is still text.

- **Who adds hubs.** Only the operator, through the environment (`SKILLS_HUB_URL`,
  `HUB_EXTRA_URLS`, space or comma separated). A person cannot add a hub from the apps. The old
  `POST /v1/agents/hub/install {url}` (§42.9.2) now answers 403 `hub.admin_only` for a URL that
  is not one of the configured hubs, unless the caller is an administrator. The skills
  collection import (§42.8) stays open to everyone: it is text only and reviewed skill by skill.
- **The hub's name.** The official hub is `enricof64/eri-hub`. Its index still declares its
  former name (`repo: <former-owner>/second-brain-hub`, which GitHub redirects): ERI reads that
  name as the official hub (`hub.catalog.canonical_repo`) for the name, the homepage and the
  source key of installed agents (`hub:enricof64/eri-hub/<id>`; an agent installed under the
  former key still counts as installed).

#### 42.12.1 Permissions, recomputed locally

`assist/hub/permissions.py` computes them from the item's own file (the `tools` of
`agent.json` or of the bundled preset) and the caller's tool catalogue (`GET /v1/agents/tools`,
§17.7). The index's `requires` adds only what cannot be computed: the tool servers' notes and
the connectors. The index is never trusted for what a tool does.

- Every entry of `tools` (a name or a pattern) becomes one row: `read`, `write`, `server`
  (an MCP/OpenAPI server: `mcp__<slug>__…` / `oapi__<slug>__…`), `device` (`device:<action>` /
  `device:*`) or `all` (`tools: null`, every tool of the role).
- **Fail-closed.** A built-in tool that is not in the read-only list (`BUILTIN_READ`) writes,
  and so does an unknown one. A server row writes when the server is not registered for this
  person, when the pattern matches none of its tools yet, or when any matched tool has a risk
  other than `read` (§19). A row also says whether its tools ask for approval and whether the
  owner marked any of them `trusted`. The install **never changes** `trusted` or any setting of
  a tool server: writes stay under the phone approval (§15, §19.3).
- Summary keys: `tools_read`, `tools_write`, `device`, `tool_servers` (`{slug, present,
  declared, template, protocol, note, self_hosted}`), `connectors`, `network` (`web` for
  `web_search` / `read_url` / Deep Research, `tool_servers` for external servers), `memory_write`
  (`remember`, `journal_note`), `all_tools`, `writes`, and `undeclared` (built-in tools the agent
  uses but its `requires.eri_tools` does not list). A skill has none of them (`writes: false`)
  and carries its review notes (§42.8).

#### 42.12.2 Verified items and items that write

- **Verified** today means **bundled** (in the image the CI built). Hub signatures (minisign over
  `index.json`, keys in `HUB_TRUSTED_KEYS`, a «Verificato» badge derived from the signature and
  a review record) come in a later PR. Until then the badges are «Incluso in ERI» (bundled),
  «Hub ufficiale» and «Altro hub», and every hub item is «Non verificato».
- An **unverified** item needs a second confirmation (`confirm_unverified: true`, otherwise 422
  `hub.confirm_unverified`).
- An unverified item whose **consented** tools write (a write row, a server row that writes, a
  phone action, or every tool) is refused with 403 `hub.unverified_writes`, unless an
  administrator set `HUB_ALLOW_UNVERIFIED_WRITES=1`. The person can untick the writing tools and
  install the rest: the gate looks at what will be enabled, not at the whole item. A literal
  built-in the person does not have is shown (as a write, fail-closed) but does not count: the
  install drops it (`unmapped_tools`), so it can never run. A pattern that matches nothing yet
  still counts. The legacy `POST /v1/agents/hub/install` applies the same rule.

#### 42.12.3 API (`/v1/hub`, a person's own token)

- `GET /v1/hub/catalog?kind=agent|skill&lang=` → `{hubs: [{id, name, url, official, verified,
  error, count}], items: [{key, hub, kind, id, name, description, emoji, color, version, licence,
  lang, languages, sha256, installed_id, verified, badge, missing_servers}],
  unverified_writes_allowed}`. `hub` is `bundled`, `default` (`SKILLS_HUB_URL`) or `x<10 hex>`
  (one of `HUB_EXTRA_URLS`). A hub that cannot be read gets `error` and the rest is still listed.
  Bad `kind`: 422 `hub.kind`. `badge` is `bundled`, `official` or `other`. Whether a hub skill
  is installed follows the language variant of `lang` (§42.9.1): clients always send it.
- `GET /v1/hub/items/{hub}/{kind}/{id}/permissions?lang=&commit=` → `{item (with instructions,
  starters, tools, or a skill's body), permissions, commit, sha256, verified, badge, blocked}`.
  `commit` pins a GitHub hub at the commit the person reviewed; `blocked` is
  `hub.unverified_writes` when the whole item could not be installed as it is.
- `POST /v1/hub/install {hub, kind, id, sha256, commit?, lang?, owner?, tools, confirm_unverified?,
  where?}` → 201.
  - **Agents.** `tools` is the list of rows the person ticked (required: 422
    `hub.consent_required`; a row the item does not have: 422 `hub.consent_unknown`). The agent
    is installed with exactly those entries (`studio.import_preset`, private, once per owner: 409
    `agents.preset_installed`); unticked tools are never enabled. `sha256` must still be the
    reviewed one (409 `agents.hub_changed`). Answer: `{agent, consented, permissions,
    missing_tools, unmapped_tools}`.
  - **Skills.** As the one-tap install of §42.11 (the text checked against the index's sha256:
    409 `skills.import_changed`), after the confirmation of an unverified item, then turned on
    (for `where` as with `/state`). A bundled skill is already there (409
    `skills.already_installed`). Answer: `{skill, hub_id}`.
  - Without `sha256` for a hub item: 422 `hub.sha256_required`; an unknown hub or item: 404
    `hub.not_found` / `hub.item_not_found`; a token that is not a person's: 403.
- nginx forwards `hub/catalog`, `hub/install` and `hub/items/<hub>/<kind>/<id>/permissions`.
- The legacy installs record the same data: `POST /v1/agents/presets/{id}/install` and
  `POST /v1/agents/hub/install` accept an optional `tools` (absent = every tool listed, as the
  reviewed card showed them), `POST /v1/skills/catalog/install` and hub collections set the
  skill's hub fields.

#### 42.12.4 What is stored (additive migrations)

- `agents.sqlite` migration 5: `hub_ref` (`<owner>/<repo>/<id>@<commit>`, `<host>/<id>` for an
  index URL, `bundled/<id>`), `hub_version`, `hub_sha256` (the reviewed `agent.json` bytes, or
  the bundled preset's canonical JSON) and `hub_base` (the `agent_versions` number holding the
  installed snapshot: the base of the three-way merge, §185.4). `meta.consent = {tools,
  declined, version, at, by}`. The agent view adds `hub` and `consent`. `PATCH` cannot set them.
- `skills.sqlite` migration 5: `hub_ref`, `hub_version`, `base_sha256`, `base_body` (the text as
  installed). A skill view adds `hub: {ref, version, base_sha256}`. Editing the skill keeps them.

#### 42.12.5 Clients

- **Web** (Studio → «Hub»): the catalogue with a filter (all, agents, skills), the badges, and
  «Vedi e installa»: the consent screen groups the rows (reads; writes, «ti chiederà sempre
  l'approvazione»; tool servers present or missing, with a link to «Sorgenti di strumenti»;
  phone actions; connectors; network; memory), one checkbox per row, the full instructions or
  skill text (collapsed), and the confirmation of an unverified item. «Installa» stays disabled
  while the selection would be refused.
- **Android**: unchanged in this PR. The Studio still installs the bundled presets
  (`/v1/agents/presets/{id}/install`, now recorded with their hub fields and a consent of every
  listed tool); the hub view and its consent screen come later.
- **Env**: `HUB_EXTRA_URLS`, `HUB_ALLOW_UNVERIFIED_WRITES` (`.env.example`, `docker-compose.yml`).

Not in this PR: update checks and the three-way merge (PR 2), the bundled presets published as
hub items and «Le mie aggiunte» (PR 3), signatures.

