## 806. Native wiki: a shared module in ERI Note and ERI Work (2026-12-01, branch `docs/track-wiki-specs`)

Design and plan; **nothing is implemented**. Every statement about the code was read on `origin/main` (32a21ae8f) on 2026-12-01.
Companion documents: [`docs/design/2026-12-01-wiki-research-and-mcp.md`](../../design/2026-12-01-wiki-research-and-mcp.md) (the best-of
research with sources, the Obsidian gap list, the MCP comparison), §807 (memory) and §808 (graph v2).

The owner's decision: ERI gets **its own native wiki**, the *organised* counterpart of quick, disorganised notes. Notes stay what
they are (§24, §246); the wiki is where a person keeps a book for a product, a commercial roadmap, a manual, the household's
home documentation, a server runbook. It lives inside ERI Note and, per project, inside ERI Work. **The door stays open**: people
who prefer SiYuan, Obsidian or anything else must be able to use them, through open storage, import/export and the
standard-providers layer of §784, never through a hard dependency.

Non-goals, on purpose: no new app at the first round (§806.8), no live multi-user co-editing (CRDT) in the first phases, no
removal of the existing dashboard **Wiki tab and the SiYuan ingestion** (§237, §238, §242 keep working, unchanged), no
replacement of Paperless (documents) or of Notes (quick capture), no code copied from any other project (§806.9).

### 806.1 What exists today (read from the code)

| Piece | State | Where |
|---|---|---|
| Wiki tab of the dashboard | Reads SiYuan only: tree from SiYuan SQL (`hpath`, `path`, `box`), owner-only, notes cannot be created or linked from ERI; `[[wiki links]]` render as literal text; no backlinks | `mem0-dashboard/js/tabs/wiki.js` (822 lines), `wiki-model.js`, `mem0-api/mem0api/knowledge.py:48` (`/v1/knowledge/tree`), `docs/design/2026-11-16-wiki-navigation.md` |
| Notes | Own store (`brain_notes`, migration 0014) or Nextcloud Notes; categories, favourite, trash, ETag/`If-Match`; Markdown/Obsidian zip export and import since §784 block D | `mem0-api/notes_store.py`, `brain-assist/assist/notes_markdown.py`, §246, §784.8 |
| Work project «Note» tab | Points at a Nextcloud Notes folder; work spaces have **no** notes (`work_space`, §246.3) | `brain-assist/assist/work_hub.py:587-720` |
| Spaces | Personal, shared scopes (`family`), work spaces with roles and project scope | `mem0-api/spaces.py`, `docs/design/spaces-and-work.md` |
| Document RAG | Chunk ~800 chars, bge-m3, hybrid pgvector + full-text, RRF, cross-encoder rerank; SiYuan is one `source` | `mem0-ingest/ingest_core/sources/`, `eri-rag-api` |
| Graph | Memories (entity extraction) and SiYuan documents as `Document` nodes (`graph.py:182`, `:616`); no pages of our own, no links between pages | `mem0-api/mem0api/graph.py` (§808) |

### 806.2 Architecture: one shared module, hosted first inside Note and Work

**Decision (owner, 2026-12-01).** The wiki is a **shared module** (working name `core:wiki`), not an app. It is hosted first as a
**«Wiki» section inside ERI Note** (Android, iOS, web, desktop) and as the **wiki of a project inside ERI Work**. A new app costs
an application id, signing profiles and notification extension, a record in the store, notarisation, a release pipeline and CI
minutes; that price is not worth paying before the module has users. Nothing here forbids a dedicated **ERI Wiki** later, as a
thin shell over the same module.

Module boundary (what makes it extractable): it owns **model, storage and index, editor, tree, links/backlinks, search, local graph,
templates, versions, import/export**; it talks to the rest through four narrow ports and imports **no Note screen**:

| Port | What the module needs | Who provides it today |
|---|---|---|
| Identity and scope | the active person, space, allowed scopes | the apps' session; server `identity.py` |
| Navigation host | «open page X», «back», a slot for a toolbar | Note screen, Work project tab, or a dedicated shell |
| Assistant | «ask ERI about this page», tool registration | brain-assist |
| Storage root | where the vault lives (server) and a local cache (apps) | server config; app cache dir |

Server side it is a router group `/v1/wiki/*` in mem0-api with a service class that has **no import from `notes_*`**. Client side
it is a Kotlin Multiplatform module in the shared Compose code plus a web module for the dashboard (framework-free like the
other tabs); each exposes `WikiHost` (the four ports above) and nothing else. To extract it later: wrap it in an app shell that
supplies `WikiHost`; the first step costs almost nothing and is already in the plan: the dashboard gets a dedicated entry
**`/wiki`** (same module, full-window) and the desktop app a dedicated **Wiki window** (§806.7, phase W9).

### 806.3 Storage model: Markdown files in a vault, an index in Postgres

**Decision: the pages are plain Markdown files with YAML front matter in a vault folder on the server; Postgres holds a
rebuildable index.** Any editor can open the folder (Obsidian, SiYuan's Markdown import, VS Code, Syncthing, git), which is the
«open storage» half of the door.

```
<WIKI_ROOT>/<space>/<wiki-slug>/            one folder = one wiki (a «book»)
    .wiki.yml                               title, kind, icon, graph policy, template set (small, human-editable)
    <page>.md   or   <page>/_index.md       a page that has children is a folder with its own page
    _assets/<page-id>/<file>                attachments (Obsidian-friendly: not a dot-folder, see §784.8)
    _templates/<name>.md                    templates (plain pages)
```

Page file:

```markdown
---
id: 01JABCDEF...          # ULID, stable across renames; written by ERI if missing
title: Disk replacement
aliases: [Replace a disk, HDD swap]
tags: [runbook, storage]
created: 2026-12-01
updated: 2026-12-01
type: runbook             # optional «type» with typed properties (806.5)
status: draft
graph: true               # false = never in the graph (§808.4)
---
Body in CommonMark + GFM. Links: [[Other page]], [[Other page|label]], [[Other page#Heading]], ![[Other page]] (embed).
```

Why files and not only a database (decision record):

| Option | For | Against | Verdict |
|---|---|---|---|
| Files + frontmatter, index in Postgres | open, diffable, editable elsewhere, backup = copy a folder, matches the Obsidian/Logseq/SiYuan-export world | needs reconciliation when edited outside ERI | **chosen** |
| Postgres only (like `brain_notes`, §246) | atomic, simple concurrency | closed to other tools, export-only door | rejected for the wiki; right for quick notes |
| Block database (Notion data model, AFFiNE/AppFlowy) | rich types, real-time | heavy, closed formats, a sync engine | skipped (sources in the design note) |
| SiYuan as the engine | already ingested | one more service as a hard dependency, `.sy` JSON, no per-person split (§237) | stays a **connector**, not the engine |

Honest tension with §784.6, which recommended **no live Markdown-folder backend for Notes**: the reason there was concurrent
editing from several phones plus an external editor, which breaks ETag guarantees. The wiki is different in three ways that make
files viable: pages are edited far less often than notes, **the server is the single writer** for ERI clients (the apps never touch
the folder), and nothing is lost on a conflict because every write snapshots the previous text into `wiki_page_versions` (§806.6).
External edits (an Obsidian user pointing at the folder, a git pull) are picked up by a scan (mtime + content hash, every few
minutes and on demand); if a page changed on disk and in ERI since the last indexed hash, **both** survive: the disk text wins as
the current page, the ERI text is kept as a version marked `conflict`, and the page shows a banner.

**Postgres index** (migration, rebuildable from the vault at any time: `wiki rebuild`): `wiki_pages` (id, space, wiki, path, title,
hash, rev, updated, flags), `wiki_links` (src page, target page or unresolved text, kind `link|embed|mention`, anchor),
`wiki_aliases`, `wiki_tags`, `wiki_props` (page, key, value jsonb), `wiki_page_versions` (page, rev, text, who, when, `conflict`),
`wiki_chunks` (text + bge-m3 vector for the RAG). The files are the truth; the tables are a cache plus the version history.

Size and safety: a page is capped (default 512 KiB), a vault has a file-count cap, paths are validated against traversal exactly
like §784's `FileStore`, symlinks are never followed, attachments reuse the media type allow-list of Notes. The wiki never stores
secrets: the assistant tools refuse to write text matching the secret patterns already used by the privacy guard.

### 806.4 Page tree, categories, spaces and permissions

- **Tree:** folders and `_index.md` pages; a page with children is both a page and a folder (as the dashboard already does for
  SiYuan, §237). Order: natural sort, optional `order:` in front matter, drag to reorder rewrites `order:`.
- **Categories** are wikis with a `kind` in `.wiki.yml`: `server`, `home`, `work-project`, `product`, `reference`, `custom`. The
  kind only drives the icon, the default template set and the default graph policy (`reference` = excluded, §808.4).
- **Where a wiki lives, who sees it** (reuses the existing scope rules; no new permission system):

| Wiki | Space | Visible to | Writable by |
|---|---|---|---|
| Personal (Server, Notes-companion) | the person's scope | the person | the person |
| Home (shared) | `family` shared scope | members of the group | members |
| Work project wiki | the **work space** and its project | members of that project, same roles as Work (project scope, §62/§104) | by the Work role (read/write/admin) |

  A Work project wiki is **the same vault folder**, shown in two places: the Wiki section of ERI Note («Work» group) and the
  project's tab in ERI Work. It reuses the **Work-space sharing**. It must **never** use the folder-sharing of old PR 949 (that is a
  file-sharing feature with its own grants; mixing the two would create two sources of truth for «who can read this»). The server
  checks the scope on every `/v1/wiki/*` route the way `/v1/notes/*` does (every statement names the owner or the space; another
  person's page id is a plain 404).
- The server administrator's read-all rule of work spaces applies as documented there (audited, never silent).
- Public sharing of a page is **not** in scope (Obsidian Publish exists; we skip, §806.9).

#### 806.4a Two doors onto one archive (web and desktop)

Owner decision (2026-12-01): **the same archive has two entrances and never two copies.**

1. **The dedicated zone `/wiki`** (and the desktop Wiki window): left, the category tree (**Server**, **Home**, then **one group per work
   project** the person belongs to); centre, the page; at the side, backlinks and the local graph (§808, G3); a search box that covers
   **everything the person may see** (own wikis, `family` wikis, the work projects they are members of; server-side filtered by the
   same scope rule as the page routes, never by the client).
2. **The wiki inside each ERI Work project:** a «Wiki» tab that shows **only the pages of that project**: the same page ids, the same
   URLs (`#wiki/<id>`), the same editor. Opening a page from the tab and from `/wiki` is the same page; there is no copy, no sync, no
   second index entry. The tab is a filtered view: `GET /v1/wiki/pages?project=<brain_project_id>`.

#### 806.4b Linking a wiki to a project (Chat, Work, Brain): by reference, never by copy

A project is already one identifier: the first-class project `pr_<ulid>` of mem0-api (§51), reached by Chat as
`history projects.brain_project_id` (§54.3) and by Work as the project of the space. The wiki joins the same key: a wiki folder or a
single page carries **`project: <brain_project_id>`** (front matter or `.wiki.yml`); the index stores it in `wiki_pages.project_id`
(a plain column, rebuilt from the files). It is an **explicit link page ↔ project**, written by a person or by the assistant after a
confirmation, and it is a *membership of the view*, not a container: removing the link removes the page from that project's list,
not from the archive.

- **Chat project page (§809 and the redesign in old PR 950):** a row **«Wiki · N»** next to «Memory» and «Artifacts», where N = pages the
  person can read that link to this project; the row opens `/wiki` (or the app's Wiki section) **filtered by the project**. A chat
  project without a `brain_project_id` (a personal chat folder never promoted to a first-class project) shows the row only after the
  person links a wiki to it: the link creates the first-class project in the person's own space (the existing «promote» path of §126),
  it never invents a second identifier.
- **Permissions are the project's/space's** and are evaluated per request: the person sees a linked page only if they may read the
  page's *home* (§806.4c) **and** the project; the count N never counts pages the person cannot read (a count is an information leak).
  A link from a project to a page in a wiki the person does not share is shown nowhere.
- Work: members of a work project read/write its wiki by Work role; the Chat row inside a Work project is the same row.

#### 806.4c The «one home per page» rule (proposed by the owner; evaluated)

**Rule:** every page has exactly **one home**, a wiki (category or work-project wiki), and the home decides who may read and write
it. Every other relation (this runbook also concerns project X; this page is the house manual used by the Home category) is a
`[[wikilink]]` or a `project:` link, which **never grants access**.

| | One home + links (proposed) | Multi-home (a page in several wikis) | Tags only (no home) |
|---|---|---|---|
| Permissions | one answer to «who may read this»; audits are trivial | union or intersection of several rules: either leaks (union) or hides (intersection), and nobody can predict which | needs a separate ACL per page: the Notion route, heavy |
| Moving a page | move = change home; links by id survive | the page must be removed from every home | nothing to move |
| Files | one file, one folder: open in any editor | one file with several parents breaks the folder model, or needs copies (forbidden: no two copies) | flat vault, no tree |
| Navigation | a project can still list foreign pages through links, as a labelled «Related» block | natural, but the tree lies about where the page lives | search-only |
| Cost | users must pick a home | complex | users never organise |

**Verdict: accept the rule, with one refinement.** A page's home is a wiki, and a wiki's home is a **space** (personal, `family`, a
work space): permissions are inherited **down** only (space → wiki → page), the way Notion inherits permissions from ancestors by
parent pointer (source in the design note), never sideways. The refinement is a **project link with a visibility rule**: a project
list shows a foreign page only to people who can already read the page; the project link is a bookmark with an access check, not a
grant. The alternative worth keeping in the back pocket, if «move a page between homes» turns out to be a daily need: **one home plus
a first-class «mirror» entry** (a stub that embeds the page by `![[ ]]` and is subject to the embed permission check of §806.5);
we do not build it until it is asked for twice.

### 806.5 Features: what a page can do (Obsidian gap closed and improved)

The list the owner asked to verify was checked against Obsidian's own documentation (core-plugin list, Bases; sources in the
design note). Column «ERI today» is read from the code.

| Obsidian feature | ERI today | In the wiki | Improvement over Obsidian |
|---|---|---|---|
| `[[wikilinks]]`, `[[p\|label]]`, `[[p#Heading]]` | not rendered (literal text) | W2/W3 | resolves by id, so a rename rewrites nothing and breaks nothing; ambiguous titles are shown, never guessed |
| Backlinks + **unlinked mentions** | none | W2 | unlinked mentions use the alias list **and** the semantic index; one click turns a mention into a link |
| Aliases | none | W2 | also used by the assistant to resolve «the disk page» |
| Tags | notes have categories only | W2 | tags + wiki kind; tag pages are generated |
| Properties (front matter) | none | W2 | typed properties per `type:` (text, number, date, checkbox, page link, select) validated on save |
| Bases (table/list/cards/board views over properties) | none | W7 | a saved view is a small `.view.yml` next to the pages: filters, sort, columns, board by `status`. No formula language at first |
| Templates | none | W4 | templates are plain pages with `{{title}}`, `{{date}}`, `{{ask: question}}` slots; **an assistant can fill a template from a request** |
| Daily notes | the Journal exists (episodic, §journal) | W4 | a daily page is a view of Journal + tasks + calendar (read-only blocks) plus free text; no second diary |
| Transclusion `![[page#Heading]]` | none | W7 | embeds are live and permission-checked per reader; an embed of a page the reader may not see renders as «not shared» |
| Canvas (spatial board) | none | W11 (optional) | JSON-Canvas-compatible file so Obsidian can open it (format idea only, §806.9) |
| **Graph of pages**, local graph | graph has memories and SiYuan docs only | §808 | local graph at depth 1-3 inside a page; pages, entities and memories in one graph |
| Search operators (`tag:`, `path:`, `file:`, `prop:`, quotes, `-`) | full-text only | W2 | operators plus semantic fallback; the same box also searches memories and documents («everywhere» switch) |
| Plugins / API | assistant tools, MCP, REST | W5 | no plugin runtime; the REST API and the assistant tools are the extension point (smaller attack surface) |
| Version history (File recovery) | none for wiki; notes have trash | W4 | per-page versions with diff and restore, kept in `wiki_page_versions`, retention configurable |
| Sync | none for wiki | W9 | apps cache pages and sync through the API with `rev`/ETag; the server stays the writer |
| Page preview on hover, outline/TOC, note composer (merge/split), bookmarks | TOC and pinned notes exist in the dashboard (§238, §242) | W3, W7 | reuse the existing TOC and pin code |
| Publish (public site) | none | skipped | a read-only export (HTML/Markdown zip) covers the need without a public endpoint |

### 806.6 Versions and conflicts

Every write (apps, assistant, scan of an external edit) stores the previous text as a row in `wiki_page_versions` with author, source
(`app`, `assistant`, `scan`, `import`) and a `conflict` flag. `PUT /v1/wiki/page/{id}` takes `If-Match: <rev>`; a stale `rev` answers 412
with the current page, nothing overwritten (the same contract as §246.2, proved by the same style of contract test). Versions are
pruned by a retention rule (default: keep all of the last 30 days, then one per day, cap 200 per page). The assistant's edits are
always a new version, so **undo is one click** (and registers in the undo log, `undo_log.py`).

### 806.7 ERI Note UI

- **Web (dashboard):** inside ERI Note, a new section «Wiki» next to Notes; tree on the left (the existing wiki tree code is
  reused), reading view with backlinks panel and TOC, an editor with Markdown source and a rich-text toolbar (the editing model
  stays Markdown, so «source» and «visual» are two views of the same file). A dedicated full-window entry **`/wiki`** serves the
  same module. The existing «Wiki» tab keeps showing SiYuan until the migration step of §806.10 says otherwise.
- **Android and iOS:** a «Wiki» section in the shared Compose code, same module; first release is **read + edit text + search +
  backlinks**, offline read of pages opened recently; tables, canvas and embeds render read-only until W7. Cosmetic and UI
  changes are declared in the PR as the Android rule requires.
- **Desktop:** the same section, plus a **dedicated Wiki window** (a second window on the same module, no new app).
- **Accessibility and phone first:** tree is an ARIA `tree` (arrow keys, Home/End, Enter), a page is reachable by URL
  (`#wiki/<id>`), the phone shows the tree as a sheet and the page as the main screen.

### 806.8 Dedicated app: not now, and when to decide

Not in the first rounds. Revisit when **all** of these hold (measured by the existing usage counters of the module, aggregated per
person, never page content): (1) at least a quarter of active users open the Wiki section weekly for 8 consecutive weeks;
(2) at least two wikis with more than 50 pages each are in daily use, or a Work project asks for a wiki-only seat (a person who should
see the wiki and nothing else of Work); (3) the module has no import from Note screens (the extraction checklist below passes in CI);
(4) there is a person with time to own a store listing, a notarised build and a release pipeline (the team-size criterion); (5) large
screens matter: the desktop Wiki window is already used on a wide display more than the section inside Note. If only (3) holds,
keep the `/wiki` entry and the desktop window; they cost nothing. Extraction checklist: no `import` of a Note screen or Note store
type; navigation only through `WikiHost`; strings in the module's own resource bundle (i18n files via Weblate like the rest);
the server routes are already under `/v1/wiki/*`.

### 806.9 Licence and research rules (we are MPL-2.0)

Ideas and formats only; **no code is copied** from a project with an incompatible licence. Formats we read and write: CommonMark/GFM,
YAML front matter, Obsidian-style `[[wikilinks]]`, JSON Canvas (open format). Obsidian is proprietary freeware (free for any use,
the text of its licence page: «we own and reserve rights to our content, including text, images, and code in the app»): we take no
code and no assets, and we write the *format* it already shares with others. Projects whose code is **compatible and could be read
for ideas without a licence conflict**: BookStack (MIT), AFFiNE community edition (MIT), SiYuan, Logseq, AppFlowy, Docmost core (AGPL-3.0);
**not to be copied from**: Outline (BSL 1.1), Anytype (Any Source Available License), Docmost's `ee` directories, Obsidian. The
table with a URL per claim is in the design note. Dependencies we may add (MIT/BSD/Apache, vendored like `d3`): a Markdown parser, a
front-matter parser; each is checked against `THIRD_PARTY_NOTICES.md`.

### 806.10 Import, export, migration, assistant tools

**Import (each one is a job with a dry-run report, never in place):**

| Source | How | Notes |
|---|---|---|
| Obsidian vault / any Markdown folder | zip or the `FileStore` of §784; front matter kept, `[[links]]`, `![[embeds]]` and `_attachments` mapped | reuses the lenient YAML-subset parser of `notes_markdown.py` |
| SiYuan | through the existing SiYuan API (read-only SQL, as the tree does) or an exported Markdown zip | block refs become plain links; the SiYuan notebook becomes a wiki; **the existing SiYuan ingestion and tab stay** |
| Markdown / Nextcloud Notes | notes picked in the app, copied into a wiki folder | the note stays where it is |
| PDF as wiki (manual, handbook) | OCR through `ocr-proxy` (§ OCR topology), split by headings into pages, original PDF kept as attachment | the importer sets `kind: reference` and `graph: false` (§808.4); a vehicle manual of 500 pages is the model case |

**Export:** zip of the vault (the same files) plus `wiki.json` with ids and links; Obsidian opens it as is. A folder mirror
(one-way, nightly) through `FileStore`, like the notes mirror of §784 block D.

**Migration from the current SiYuan Wiki tab:** none is forced. Phase W8 adds «Import this SiYuan notebook as an ERI wiki» as a
button; the owner decides notebook by notebook. Until then both exist side by side; the RAG source stays `siyuan` for SiYuan pages and
becomes `wiki` for native pages (new source label, additive).

**Assistant tools** (brain-assist, in the Second Brain pack so they cost nothing in plain chat, §180/§745): `wiki_search`,
`wiki_read`, `wiki_list`, `wiki_create`, `wiki_update` (append/replace section), `wiki_link_suggest`. Approval rules: **reads need none**;
**creating a page** in the person's own wiki needs none but is shown in the answer; **editing an existing page** shows the diff and asks
(the default approval policy), except append-to-daily-page; **writes to a shared (`family`) or Work wiki always ask**; the assistant never
deletes a page (a delete is a human act, goes to the wiki trash for 30 days). The MCP (brain) gets read tools only at first (`search_wiki`,
`get_wiki_page`) and write tools in a later pack (design note, MCP section).

### 806.11 Phased delivery: each phase is ONE feature = ONE PR, in this order, one at a time

| Phase | PR (one feature) | Surface | Done when |
|---|---|---|---|
| W1 | Vault storage + page CRUD + tree + versions-table, REST `/v1/wiki/*`, contract tests (ETag, 412, traversal) | server | contract suite green on an in-memory and a Postgres store |
| W2 | Index: links, backlinks, aliases, tags, properties, unlinked mentions, search operators, RAG source `wiki` | server + ingest | rebuild-from-vault test; search finds renamed pages |
| W3 | Web: Wiki section in Note and `/wiki` entry (tree, reader, editor, backlinks panel) | dashboard | headless-browser check on a synthetic wiki |
| W4 | Versions UI, templates, daily page | server + web | restore and diff work; template slots |
| W5 | Assistant tools + approval rules + undo | brain-assist | eval cases in the existing policy harness |
| W6 | Import: Obsidian/Markdown folder; export zip; vault mirror | server + web | round trip proven |
| W7 | Properties tables (views), embeds/transclusion | server + web | permission-checked embed test |
| W8 | Import: SiYuan notebook and PDF-as-wiki (reference flag) | server | the reference page never enters the graph (§808) |
| W9 | Work project wikis and `family` home wiki, scope tests; desktop Wiki window | server + web + desktop | isolation tests in the style of `test_isolation.py` |
| W10 | Android + iOS Wiki section (read, edit text, search, backlinks, offline cache) | apps | contract tests on the shared module |
| W11 | Canvas (optional), local graph in the page (needs §808 G2) | web | only if W3-W10 are used |

The server is fragile: each PR is built and tested by CI, not on the server. **First implementation PR to propose: W1**, because
everything else is a client of its contract.

### 806.12 Tests and what is verified

Verified by reading: §784, §246, the dashboard wiki code and tree route, `graph.py`. **Not verified:** no code was written; Obsidian's search
operator names and the JSON Canvas format are from the vendor's public documentation and common knowledge and are **to be re-checked
in W2/W11** before being written as fact in user-facing text.

### 806.13 Implementation notes and contract (2026-12-01, PR `d6e9778e0`)

Implemented behind `WIKI_ENABLED` (default off; migration `0025_wiki`, new tables only, rollback in `db/rollback`). Code: `mem0-api/wikilib/`
(`fm` front matter and Markdown facts, `vault` safe files, `index` memory and Postgres stores, `access`, `service`, `routes`, `transfer`),
`brain-assist/assist/wiki.py` (the proxy the apps and the web use) and `brain-assist/assist/tools/wiki.py` (the assistant tools, `wiki` pack).

- **REST** (`/v1/wiki/*`, public via brain-assist `/assist/v1/wiki/*`; the same handlers under `/v1/internal/wiki/*` with `as_user`): `status`, `wikis`
  (+ `/{space}/{slug}`, `tree`, `templates`, `daily`, `trash`, `scan`, `views`, `export`, `import`, `import-pdf`, `import-siyuan`, `assets/{path}`),
  `pages?space&wiki&project`, `page/{id}` (GET with `ETag`; PUT needs `If-Match: "<rev>"`: 428 without, 412 with the current page in `page`, 409
  `wiki.conflict` when the file changed on disk), `page/{id}/edit|move|restore|purge|versions|diff|backlinks|outgoing|mentions|link-mention|render|daily`,
  `search`, `query`, `projects/{pr_id}/summary` (the count of «Wiki · N», only what the caller may read).
- **Spaces**: `personal:<user>`, `shared:<scope>`, `ws_<ULID>`; a miss is always a plain 404; a read-only role gets 403 on write.
- **Addresses**: native pages are `#wp/<id>` (`#wiki/<id>` stays the SiYuan tab's); `/wiki` and `/wiki?project=pr_...` serve the standalone page.
- **Graph hook** (§808): every page answers `graph_eligible` and `graph_attrs` (the attribute form `graph_exclusions.decide` reads, produced through
  `attrs_from_front_matter` when that module exists); `kind: reference` wikis and PDF imports carry `graph: false`.
- **Assistant tools** (`wiki_search`, `wiki_read`, `wiki_list`, `wiki_link_suggest`, `wiki_create`, `wiki_update`): reads free; creating in the own wiki
  direct; every edit and every write to a shared or work wiki is a draft with `confirm_id` after a later yes; appending to the own daily page is the one
  direct edit; there is no delete tool; each assistant write is a new version (`source=assistant`).
- **Not done in this PR**: W11 (canvas, local graph; conditional in the spec), the nightly folder mirror of the vault, the semantic layer of unlinked
  mentions, the `wiki` RAG source in mem0-ingest, `daily_blocks` wiring (Journal, tasks, calendar blocks are a hook that returns nothing yet).

### 806.14 Closing the wiki, part 1: navigation and reader (2026-12-02)

First of three PRs that finish the wiki (reader and navigation, then editor and image upload, then code blocks, templates, quick switcher, trash).
Decisions: the editing model stays Markdown (806.7); highlighting stays the in-house `highlight()` (web) and `highlightedCode` (Kotlin); the SiYuan tab stays.

- **Server**: `POST /v1/wiki/page/{id}/duplicate` (`{title?}`, 201 + `ETag`): one page, never its children; same folder, text, tags, type, status and
  plain properties; no aliases (they belong to the original's name), a fresh id, title «<title> (copy)» unless named. A rename already keeps the old
  title as an alias (806.6), so `[[Old title]]` keeps resolving: no text is rewritten. A move is by id.
- **Web reader**: pinned and recent pages, search that marks the terms (each piece escaped on its own) and can be scoped to one wiki or all, hit rows
  show their place, reference wikis (`kind: reference`) muted and last, a «more» menu (history, rename, duplicate, move, delete) with real dialogs
  instead of `window.prompt/confirm`, undo after delete, loading skeleton, retry on errors, zoomable images, a wrap toggle on code blocks.
- **Phones**: a page's `../_assets/...` pictures are resolved with `WikiLogic.assetPath` (the same rule and the same case table as the web's
  `assetPath`), fetched through `WikiApi.asset` with the bearer token (at most 3 at a time, a 24 MiB in-memory LRU), shown by the shared
  `BitmapImage` of `:core:designsystem` (tap = zoom, retry when missing). `ChatMarkdown` never hands a web address to the host's image loader.
- **Parity**: `WikiLogic.groupWikis` gains the `Reference` group like the web; `assetPath` is driven by one table in `wiki-asset-url.test.mjs` and `WikiLogicTest`.

### 806.15 Closing the wiki, part 2: editor and pictures (2026-12-02)

- **One set of text transforms.** The wiki editor no longer carries its own copy of bold, lists, quotes, links, indent and Enter/Backspace continuation:
  `js/md-format.js` (the Note editor's transforms, moved out of `tabs/`, mirrors `NoteDoc.kt`) is the only implementation, and `js/wiki/md-edit.js`
  is a thin adapter plus what only a wiki page has (heading cycle, code block with language, `[[wikilinks]]`, pictures, the `/` menu).
  On the phones the editor transforms are `MdEdit` in `:core:model` (text and selection); the Notes app edits by blocks (`NoteDoc`), a different model,
  so nothing is shared there except the **photo picker** (`NoteTools`, handed to the wiki as `WikiMedia`) and the image cache/zoom (`ImageBitmapCache`, `BitmapImage`).
- **`/` menu** (web): at a line start or after a space, never in a URL or a code block; headings, lists, to-do, quote, code, table, picture, page link, callout,
  divider, date. Toolbar, shortcuts and the autosave are unchanged.
- **Upload**: `POST /v1/wiki/wikis/{space}/{slug}/assets?filename=` (raw bytes, write access; through brain-assist up to 11 MiB on this route only, 4 MiB elsewhere).
  png, jpeg, gif or webp judged by the first bytes (never by the name, no SVG), at most 10 MiB, stored at
  `_assets/uploads/<year-month>/<safe-name>-<sha1[:10]>.<ext>`; the same bytes land on the same path. Answer `{path, type, size, name}`; errors `wiki.bad_asset`
  (415/422) and `wiki.too_large` (413). The editor asks for the alt text, then writes `![alt](../_assets/uploads/…)` with one `../` per folder of the page (`assetRef`,
  the exact inverse of the reader's `assetPath`; one case table in web and Kotlin tests).
- **Where**: toolbar button and `/picture` (file chooser: gallery and camera on a phone), paste of a clipboard image, drag and drop (web); toolbar button on Android and iOS.

### 806.16 Closing the wiki, part 3: code blocks, quick switcher, trash (2026-12-02)

- **Quick switcher** (web): Ctrl/Cmd-K (not inside the editor, where it stays «link») or the search button of the sidebar. Empty = pinned then recent;
  typed = the open wiki's pages by title and alias (prefix, word start, contains, letters in order; favourites first), and from two letters on the
  server search of every wiki is merged underneath. Ranking is `switcherItems` in `js/wiki/model.js` (pure, tested).
- **Code blocks**: the toolbar and `/code` ask for the language (web: filterable list; phones: a menu), then write the fence with it; the readers highlight with the
  in-house tokenizers (`highlight()` on the web, `highlightedCode` on the phones), with copy and a wrap toggle. The editor's live preview highlights too; the
  text box itself stays plain (an overlay highlighter was cut: it misaligns with the caret on phones). `CODE_LANGS` is one list in `model.js` and `WikiLogic`.
- **Trash**: restore and, new, «Delete for good» (asks first, `DELETE /page/{id}/purge`); deleting a page offers Undo for 8 seconds.
- **Mermaid: cut.** The library is about 2.5 MB of JavaScript plus a licence notice to vendor for a feature that appears in few pages; the CSP would allow it
  (`style-src 'unsafe-inline'`) but a diagram block shows its source, which is readable and diffable. Revisit if pages with diagrams appear.
