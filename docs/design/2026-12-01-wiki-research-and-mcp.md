# Wiki research, Obsidian gap, and the one-or-two MCP question (2026-12-01)

Status: **research and recommendation (2026-12-01)**; what was adopted is in SPEC §806-§809.

Companion of SPEC §806 (wiki), §807 (memory), §808 (graph), §809 (project hub). Everything about **our** code was read on `origin/main`
(32a21ae8f). Everything about **other projects** was read from the page cited next to it on 2026-12-01; a claim that a page did not
state is marked «not stated». Rule: we are **MPL-2.0**; we take ideas and open formats, never code from an incompatible licence.

## 1. Best-of table (compact)

| Project (source) | Licence (as stated by the page) | Does best | We take | We skip | Licence implication |
|---|---|---|---|---|---|
| Obsidian ([core plugins](https://obsidian.md/help/plugins), [Bases](https://obsidian.md/help/bases), [licence](https://obsidian.md/license)) | Proprietary, free for personal/commercial use; «we own and reserve rights to our content … code in the app» | Plain-Markdown vault, backlinks + unlinked mentions, properties, Bases (`.base` views: table/list/cards/kanban/map; filters, formulas), canvas, templates, daily notes, file recovery, graph | Vault layout, `[[links]]`, front matter, backlinks/unlinked mentions, saved property views, version recovery, daily page idea | Publish, Sync, plugin runtime, formulas at first | **Formats and ideas only**; no code, no assets |
| Logseq ([repo](https://github.com/logseq/logseq)) | AGPL-3.0 | Outliner + Markdown/Org files, plugin API, PDF annotation; a DB version in beta | Files-as-truth model, the lesson that a DB rewrite is risky (the page warns of data loss in beta) | Outliner-only editing, plugin API | AGPL: ideas fine; code technically reusable but not planned |
| AFFiNE ([repo](https://github.com/toeverything/AFFiNE)) | MIT (community edition) | Docs + whiteboard on one canvas, local-first, CRDT sync | «Page and canvas are one surface» (our optional canvas, W11) | CRDT engine (too heavy for the first phases) | MIT: compatible |
| AppFlowy ([repo](https://github.com/AppFlowy-IO/AppFlowy)) | AGPL-3.0 | Databases with rows that are pages, kanban views | «A database row is a page» (our typed properties + views) | Whole stack (Flutter/Rust) | AGPL: compatible |
| Anytype ([repo](https://github.com/anyproto/anytype-ts)) | Any Source Available License 1.0 (not OSI) | Objects with user-defined types and relations, local-first and E2E-encrypted | Typed pages (`type:` + properties) | Its sync protocol and licence | **Not copyable**; ideas only |
| Outline ([repo](https://github.com/outline/outline)) | BSL 1.1 | Collections, realtime collaboration, markdown compatible (as stated) | Collections as a navigation idea | Everything else (details not stated on the page) | **Not copyable** (source-available, not open source) |
| Docmost ([repo](https://github.com/docmost/docmost)) | AGPL-3.0 core; `ee` directories under a commercial licence | Spaces, groups and permissions, page history, comments, diagrams | Space → page permission inheritance, page history UX | `ee` features (never read or copied) | Core compatible; **do not touch `ee`** |
| BookStack ([repo](https://github.com/BookStackApp/BookStack)) | MIT | Book/chapter/page hierarchy (not stated on the page; known product trait) and simple permissions | The «book» metaphor for a product manual (wiki kind `product`) | PHP stack | MIT: compatible |
| SiYuan ([repo](https://github.com/siyuan-note/siyuan)) | AGPL-3.0 | Block references, `.sy` JSON documents, SQL over blocks, Markdown export, API | Export/import path and the API connector (we already read it) | Block-level storage as our format | AGPL: compatible; stays a **connector** |
| Notion ([data model](https://www.notion.com/blog/data-model-behind-notion)) | Proprietary SaaS | Block tree with `parent` pointer for permissions and `content` pointers for order; type decoupled from properties | Permission inheritance **down** the tree, stable ids, type-vs-properties separation | Block-everything storage | Ideas only |
| Tana ([supertags](https://outliner.tana.inc/learn/features/supertags)) | Proprietary SaaS | Supertags: a tag gives a node a typed template of fields; collections by tag, table views | `type:` templates with fields | Outliner model | Ideas only |
| Capacities ([site](https://capacities.io/)) | Proprietary SaaS | Object types, daily note as entry point, @-mention creates an object, unlinked mentions, related content | Daily page as inbox; @-mention to create a linked page | — | Ideas only |
| Heptabase ([site](https://heptabase.com/)) | Proprietary SaaS | Cards on whiteboards, spatial thinking | Optional canvas of page cards (W11) | Card-first model | Ideas only |
| 3d-force-graph ([repo](https://github.com/vasturiano/3d-force-graph)) | MIT | three.js/WebGL force graph with size, label, visibility filters | **Vendor it** for graph v2 (§808) | — | MIT: compatible, notice in `THIRD_PARTY_NOTICES.md` |
| Hindsight ([repo](https://github.com/vectorize-io/hindsight)) | MIT (LICENSE file read) | Retain/recall/reflect memory with entity, temporal, semantic and graph retrieval | See §807 | Running its service | MIT: compatible |

Notion's blog does not cover transclusion; Docmost's and Outline's page text did not list every feature; those cells use only what was stated.

## 2. Obsidian: what it has, what we lack (verified list)

Verified against Obsidian's [core-plugin list](https://obsidian.md/help/plugins) (backlinks incl. unlinked mentions, Bases, Bookmarks, Canvas,
Daily notes, File recovery, Graph view, Note composer, Outgoing links, Outline, Page preview, Properties view, Publish, Search, Slides, Sync,
Tags view, Templates, Unique note creator, Workspaces) and [Bases](https://obsidian.md/help/bases). The owner's list was right and incomplete: **add** page preview on hover,
outline, note composer (merge/split), bookmarks, workspaces, unique-note creator, slides. Aliases, embeds `![[ ]]`, block references and search
operators are Obsidian Markdown/search features not covered by those two pages; they are listed in §806.5 and flagged to re-check in W2.

Status in ERI and the plan are in §806.5; the improvements are: ids instead of titles for links, permission-checked embeds, assistant-filled
templates, daily page as a view of Journal + tasks + calendar, one search across wiki + memories + documents, page versions with one-click undo.

## 3. One MCP or two? (numbers from the code)

**Method:** static read of `mem0-mcp/server.py` and `eri-coding-mcp/server.py` (decorator `@mcp.tool`), an estimate of the schema as
`name + docstring + (parameter name:type + ~40 characters of JSON-schema overhead) per parameter`, divided by 4 characters per token. No model was run;
treat the totals as ±20%.

| | brain (`mem0-mcp`, :8767, token scope `brain`) | code (`eri-coding-mcp`, :8768, token scope `coding`) |
|---|---|---|
| Tools | **31** | **31** distinct (33 registrations: two are alternates by `KIWIX_URL`/`DOCS_INDEX_URL` and deprecated aliases) |
| Schema size | **~3,600 tokens** (14.3k chars) | **~3,100 tokens** (12.9k chars) |
| Heaviest | `count_documents` 1.3k chars, `list_documents` 1.3k, `ask_brain` 1.0k, `update_task` 0.7k | `docs_search` 1.2k, `architecture_diagram` 1.0k, `search_offline_docs` 0.9k |
| Both attached | **~6,700 tokens on every session** | |
| Proposed «core» packs | 12 tools ≈ **1,350 tokens** | 8 tools ≈ **630 tokens** |

So a client that attaches both pays about **6.7k tokens before the first word**, of which a typical session uses perhaps 4-8 tools. A merged server would
cost the same **unless** it is lazy; merging alone saves nothing but a handshake.

**What the code says about trust.** The two servers already differ where it matters: `build_auth(..., bearer_scopes=["brain"])` vs
`["coding"]`; owner-only tools are gated by `_require_owner()` (brain) and by `CODING_OWNERS` (coding); a work-space token reaches the coding server (SPEC §67)
without reaching the personal brain. One merged server would have to re-implement per-tool scope checks for every call and would make an error in one tool a leak across
worlds; two token scopes make the boundary a property of the credential, not of each handler. **Evidence supports the lead's view: keep two.**

**Duplicates and overlaps found** (to dedupe, ~6 tools): `ask_brain` already fans out to coding sessions, so `search_coding_sessions` overlaps it (keep the coding one for code-only
callers, but share the implementation); `search_offline_docs`/`read_offline_doc` registered twice (alternate backends and deprecated aliases, ~0.9k chars each);
`save_note`/`append_note` (brain) vs `save_project_doc`/`get_project_doc` (coding) write to the same knowledge store with different names; `where_am_i`/`where_was_i` (location)
vs `work_context` are different data but the same naming pattern that confuses models; `docs_search`/`docs_open`/`docs_sources` vs `search_offline_docs`/`read_offline_doc`. Docstrings
over 600 characters (6 tools) can lose ~35% with no loss of meaning.

**Lazy packs, compatible with every client.** SPEC §180 and §745 are in-process packs for brain-assist; they depend on the harness controlling the tool list.
External MCP clients (Claude, Codex, Pi, Hermes-style) differ in whether they honour `tools/list_changed`; Pi uses a lazy proxy adapter that costs ~200 tokens. So the packs
must be **static and chosen by the connection**: `/mcp?packs=core,tickets` (or a pack list stored in the token), plus a tiny `list_packs`/`load_pack` pair for clients that
do handle list changes. Expected result: ~2.0k tokens for both cores (**−70%**) and an opt-in route to the other 40 tools.

**Recommendation.** Keep **two servers**; (1) trim docstrings and dedupe (~6 tools, −25% schema); (2) static packs per connection on both
(core ≈ 1.35k / 0.63k tokens); (3) one shared helper for owner gating, so the boundary is tested once; (4) read-only wiki tools join the brain core (`search_wiki`, `get_wiki_page`)
only after trimming, so the total does not grow; write tools live in a pack. Challenge result: nothing in the evidence argues for a single server.

## 4. Is `agentmemory` still worth keeping?

Facts: a container on :3111 behind `agentmemory-gateway` (:3110, ERI tokens, scope check against mem0-api) from the npm package `@agentmemory/agentmemory` running on the `iii` engine
(licence **Apache-2.0 AND Elastic-2.0**, which forbids offering it as a managed service; so the image is **never published** by us, `docs/agentmemory.md`). It is
already documented as a **side dependency**: ERI starts without it. Consumers: the dashboard's «AgentMem» tab, ERI Code's lessons (`CODE_AGENTMEMORY_URL`,
best effort), the health page. It is a third store beside mem0 memories and the coding-session journal.

What it does that eri-brain does not (from its documented skills/hook set and our docs): **automatic per-observation capture through agent hooks** during a session (not only a summary at
session end, which is all our SessionEnd hook does); **hybrid BM25 + vector + graph search** over those observations; slash commands for recall/remember/forget; a **handoff**
that resumes the last session. What eri-brain does that it does not: user identity and grants, work-space isolation, provenance, supersession, confirmation by a human.

**Recommendation: keep as optional for now, do not retire; decide by measurement; plan to migrate the one valuable capability.** Evidence needed (not collected): how many ERI Code
sessions actually received a lesson from it in the last 30 days, and how often a lesson was used. If low: retire (the gateway and store are a cost: 2 GB limit, an unpublished image, a
licence that stops forks from running our build). If the observation capture is what people value: add an **`observe` tool/hook to eri-coding-mcp** that writes compact observations as
coding-session sub-entries (searchable by the existing session search and, later, by the reflect job of §807), then retire the third store. Either way nothing is removed in this PR.

## 5. Sources not reached

The ACL demo PDF of Hindsight could not be text-extracted (compressed PDF); the arXiv abstract was used instead. AppFlowy's and Outline's pages did not describe data models or feature lists; the table says
«not stated» rather than filling the gap.
