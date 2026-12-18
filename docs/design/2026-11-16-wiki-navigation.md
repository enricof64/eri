# Dashboard Wiki: making it navigable (2026-11-16)

Status: **design / audit (2026-11-16)**. Path names such as `mem0-dashboard` are historical: the dashboard is now `eri-brain-dashboard` (the wiki tab is `js/tabs/wiki.js`). Check the SPEC wiki sections for what shipped.

Owner's complaint: «the Wiki page of the dashboard is very hard to navigate».

## What the tab does today (read from `mem0-dashboard/js/tabs/wiki.js`, seen in a headless browser on a synthetic 49-note wiki)

- The «tree» is **not a tree**. It is built from `/rag/sources?source=siyuan`, which
  carries only `doc_id`, a title and a chunk count: no path, no parent. Notes are
  grouped by notebook (one group per owner) and then sorted alphabetically in ONE
  flat list. Screenshot: 49 notes under «Projects», `Alpha, Backups, Beta, Book 1,
  Book 10 … Book 9, Changelog …` interleaved; four different pages called
  «Overview»/«Setup» are indistinguishable because the folder they live in is lost.
- The breadcrumb is `Notebook › Title`: never the folder path.
- Nothing is addressable: opening a note changes no URL, so reload drops you back
  to «Pick a note…», the browser Back button leaves the tab, a note cannot be
  linked or bookmarked.
- The tree is an inner scroller (`max-height: 100vh - 200px`) with no memory:
  collapse state is lost on every render, the open note is highlighted but the
  list never scrolls to it.
- Notes created in SiYuan show only after the next ingest (up to 6 h).
- Search replaces the tree with results (full-text only, no recent/pinned,
  no keyboard shortcut); `[[wiki links]]` in a note render as literal text;
  no table of contents, no backlinks, no previous/next.
- Phone: the same flat list fills the screen, then the note replaces it
  (`has-note`); there is no way to see where you are.

## Server facts

- `/api/v1/knowledge/*` (mem0-api) is **owner-only** (`require_owner()`), already
  covered by `OWNER_ROUTES` in `mem0-api/tests/test_isolation.py`. SiYuan itself
  has no per-person split: notebooks map to an owner in `siyuan_notebook_owners`.
- `/api/` in the dashboard nginx is a generic proxy (only `/assist/v1/` has an
  allowlist), so a new mem0-api route needs no nginx change; the allowlist test
  keeps passing because the new path is called through `api()`-style `/api/v1/…`.
- SiYuan's SQL API (`/api/query/sql`) already feeds the graph and the ingest and
  returns `id, content, hpath, box, updated` for every document in one call.

## Fixes, in priority order

1. **Real tree** from `hpath` via a new `GET /v1/knowledge/tree` (one SQL query,
   owner-only). Notebook → folders → documents; a document that has children is
   both a page and a folder. Folders sorted before pages, natural order
   («Book 2» before «Book 10»). Falls back to the flat RAG list when the route
   fails (not owner, SiYuan down): never an empty tab.
2. **Tree behaviour**: expanded to the open page and scrolled to it; per-device
   remembered open folders; ARIA `tree`/`treeitem`, arrows/Home/End/Enter.
3. **Breadcrumbs** with the whole path, each folder clickable (opens its page or
   toggles it).
4. **Deep links**: `#wiki/<id>` survives reload and Back/Forward (`hashchange`),
   a fresh browser opens the Wiki tab on that note.
5. **States**: loading (labelled), empty wiki (with «New note»), SiYuan down,
   note not found (the id of a deleted note), per-state retry.
6. **Quick open** `/` (Ctrl/Cmd+K is already the global «Ask the brain» palette, so
   it is NOT reused): instant title/path ranking over the tree, then full-text
   hits with highlighted snippets; **recent** (last 8 opened) and **pinned**
   notes, per device.
7. **Reading aids**: in-page table of contents for long notes, previous/next in the
   folder, backlinks (SiYuan refs table), `((id))`/`[[title]]`/relative links
   resolving to wiki pages.
8. **Mobile**: tree as a drawer opened from a «Browse» button, closed after a pick.

Out of scope: drag-and-drop reordering, renaming/moving documents, multi-select.

## Plan

- PR 1: 1-5 (route, `js/tabs/wiki-model.js`, sidebar, breadcrumb, hash).
- PR 2: 6.
- PR 3 (if time): 7-8.

Pure logic lives in `wiki-model.js` (tree building, natural sort, route parse/build,
breadcrumb, ranking, snippet clip) with node tests; the DOM stays in `wiki.js`.
