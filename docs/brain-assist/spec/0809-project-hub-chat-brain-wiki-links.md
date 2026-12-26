## 809. Project hub: one project id, and Chat · N, Brain and Wiki · N rows in every project page (2026-12-01, branch `docs/track-wiki-specs`)

Design and plan; **nothing is implemented**. Code facts read on `origin/main` (32a21ae8f) on 2026-12-01.

Owner request: in the **project view of ERI Brain** (the app and the Second Brain dashboard, which today list the project's memories, documents and
tasks) add a pointer to the **chats of that project**, for non-Work projects (ERI Chat projects) **and** Work projects; and symmetrically, from the
project page of Chat and of Work, a pointer to the **Brain view of the project** (memories, documents, tasks, wiki). Rows «Chat · N» and «Wiki · N»
in all project pages. One identifier, no copies, permissions respected, deep links between apps, one feature = one PR.

### 809.1 What exists (so we add rows, not a model)

| Fact | Where |
|---|---|
| A **first-class project** `pr_<ulid>` (+ `slug`, optional `key`) lives in **one space**; links of kind `repo · code_path · graph_repo · chat_folder · journal_slug · siyuan_doc · nextcloud_folder · calendar · agent_scope · tracker` | §51, `mem0-api/projects.py`, `packages/brain_core/scopes/spaces.py:789` |
| A **chat project** (history store, «folder») has a nullable **`brain_project_id`**; in a **work space** it is **required** (`422 history.project_required`); unique per `(owner, brain_project_id)`; `project_for_brain(owner, brain_project_id)` resolves it | §54.3, `brain-assist/assist/history/migrations.py:237`, `history/store.py:219` |
| `space_of(uid, project_id)` resolves the space of a project, so a request naming a project needs no space header | §128, `assist/project_spaces.py` |
| The **Work project hub** already has a `chats` section (the project's chat folder as the caller sees it, shared and own private) and `memory`, `docs`, `tickets`, `code` | `brain-assist/assist/work_hub.py` (§61, `_chats` at `:261`), dashboard `tabs/progetti.js` (tabs: Panoramica · Ticket · Codice · Mappe · File · Architettura · Note · Documenti · Chat · Membri) |
| The **legacy Brain registry** (`projects` table, global `slug`, MCP `list_projects`/`create_project`, owner-only) mirrors a first-class project of the person's personal space through `legacy_slug` (dual write) | `mem0api/project_registry.py`, `projects.py:141-203`, `mem0-mcp/server.py:801-840` |
| Memories carry `project` = the **legacy slug** (tag-like metadata), not the `pr_` id | `eri-brain` docs: «optional `project` (slug)» |
| Deep links in the apps: `brain://chat`, `brain://code` (Android manifest of ERI Chat), `eri://oauth/callback/<app>` (sign-in only), `eri-chat://` on iOS (free account, no Associated Domains), web `#wiki/<id>`, `chat.html?c=<id>`, `/?tab=note`; Universal/App Links need `/.well-known/` files (§766.1 lists the iOS one as not done) | `apps/brain-android/app-chat/src/main/AndroidManifest.xml`, §766, `docs/design/2026-11-15-ios-push-and-background-sync.md:81` |

**The gap is therefore small:** the identifier already exists (`pr_<ulid>`), Chat already stores it (`brain_project_id`), Work already shows
chats. Missing: (a) the **Brain-side project view** (dashboard Projects of the Second Brain, the Brain app's project card) has no Chat row;
(b) **personal (non-Work) chat projects without `brain_project_id`** have no Brain identity at all; (c) the **Chat project page** has no «Brain»
or «Wiki» row; (d) there is no common **link format** for «open this project in the other app».

### 809.2 One identifier, one mapping (no copy)

**Rule: the project is the first-class `pr_<ulid>` of mem0-api. Everything else is a reference to it.**

- Chat: `projects.brain_project_id` (exists). Wiki: `project:` front matter / `wiki_pages.project_id` (§806.4b). Memories: legacy `project` slug, resolved
  to `pr_` through `legacy_slug` (read side only; a memory is not rewritten). Journal: `journal_slug` link. Folders and repos: existing links.
- A **personal chat project with no `brain_project_id`** gets one **lazily and explicitly**: when the person opens the project's Brain/Wiki row, or links
  anything to it, the server creates the first-class project in the person's own space (the same «promote» path as the default projects space, §126) and
  writes `brain_project_id` into the chat folder. No background backfill (it would create identifiers for folders the person never meant to organise).
- A resolver in mem0-api: `GET /v1/projects/resolve?chat_folder=<id>|legacy_slug=<slug>|wiki=<id>` returns `{project_id, space_id}` or 404; clients
  never join by name. Owner and members only (it answers the same 404 as «not found» for a project the caller cannot see).

### 809.3 The rows, in every project page

| Page | Rows it gets | Source |
|---|---|---|
| Brain: project view (dashboard and app) | **Chat · N** (opens the project's chats), Wiki · N, plus today's memories/documents/tasks | N from the chats section of the hub for the caller |
| Chat: project page (the redesign in old PR 950: tabs Context/Instructions, rows Memory and Artifacts) | **Brain** (opens the Brain view of the project), **Wiki · N** | `brain_project_id` |
| Work: project page | **Brain** (memories, documents, tasks), **Wiki · N** (the Wiki tab of §806.4a, same row), Chat already exists as a tab | hub |

The count N always comes from the **caller's** view: it is computed server-side by the same routes that list the items (never a cached global
count), so a person who cannot read a chat or a page does not count it. A project the person can see but where they can read nothing of a kind
shows the row with «0» only if the kind is enabled; otherwise the row is hidden (no hint about hidden content).

### 809.4 Permission resolution

- **Chats:** the existing visibility (`scope="all"`, shared + the caller's own private ones; a private chat is never listed to others, §54). The Brain-side row
  calls `GET /v1/app/spaces/{sid}/projects/{pid}/hub?sections=chats` (or the same `_chats` function) **as the caller**; mem0-api never reads chats itself.
- **Wiki:** page visibility = home rule (§806.4c) AND project visibility; the link never grants access.
- **Shared folders (PR old PR 949):** the chats of a project attached to a shared folder show **only what the person may see**: the chat list is still filtered by chat
  visibility; folder membership is **not** an alternative path to chats. A folder share can make a project's *files* visible; it does not make its chats or
  wiki pages visible unless the person is also a member of the project/space. The two permission systems are not merged: a row appears only when the
  person passes the check of the system that owns the item.
- A non-member never learns that a project exists (404, not 403), as for other `/v1/spaces` routes.

### 809.5 Deep links between apps

One link grammar, three transports; every transport carries the same payload `(project_id, section)` and nothing sensitive:

| Transport | Form | Status |
|---|---|---|
| Web | `/projects/<pr_id>?tab=chats|brain|wiki` on the dashboard; Chat page `chat.html?p=<pr_id>`; wiki `#wiki/...?project=<pr_id>` | new, trivial (read by the existing boot code) |
| Android | `brain://project/<pr_id>?section=…` (new `data` entry next to `brain://chat`, `brain://code`) | scheme exists, host is new |
| iOS | `eri-chat://project/<pr_id>?section=…`, Universal Links later (needs the `apple-app-site-association` and Associated Domains of §766.1) | scheme exists |
| Desktop | the same URL form is handled by the app window, else the web link opens in the browser | uses continuity code of §766 |

Rules: the receiving app **re-checks the permission** (a link is never an authorisation); if the app that owns the target is not installed, the row opens the
web page (the web URL is always the fallback); links carry ids, not names; `project_id` is validated against `pr_[0-9A-HJKMNP-TV-Z]{26}` before use.

### 809.6 How this combines with old PR 950 and old PR 949

- **#950** (the redesigned ERI Chat project page): the new rows are the same list-row component as «Memory» and «Artifacts»; the PR for this section **waits for
  old PR 950 to merge** and adds its rows in that structure, so it neither conflicts with nor re-implements the page. Nothing here changes old PR 950's data.
- **#949** (shared folders): see §809.4; the folder-sharing grants are never used to answer a chat or wiki permission question. If old PR 949 later adds «chats of a
  shared folder», that listing must call the same visibility function, not a new one.

### 809.7 Phases (each ONE feature = ONE PR, in order)

| Phase | PR | Surface |
|---|---|---|
| P1 | `GET /v1/projects/resolve` + lazy `brain_project_id` creation + tests (isolation: another person's project is a plain 404) | mem0-api + brain-assist |
| P2 | Brain-side project view: **Chat · N** row (dashboard Second Brain first), via the hub `chats` section | dashboard |
| P3 | Chat project page: **Brain** and **Wiki · N** rows (after old PR 950 merges) | dashboard + apps |
| P4 | Work project page: **Brain** row and the Wiki tab (needs wiki W9, §806.11) | dashboard |
| P5 | Deep-link grammar: web routes first, then `brain://project`/`eri-chat://project`, then Universal/App Links | web, Android, iOS, desktop |
| P6 | Brain app (Android/iOS) project card with the Chat row | apps |

**First implementation PR: P1** (server only, no UI, unblocks the rest).

### 809.8 Tests and what is verified

Verified by reading the code named in §809.1. Not verified: the exact shape of the Brain app's project card (not read), and whether old PR 950's final structure
keeps the rows named here; P3 starts by reading it.
