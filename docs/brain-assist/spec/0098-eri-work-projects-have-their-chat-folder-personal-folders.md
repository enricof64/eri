## 98. ERI Work projects have their chat folder; personal folders become projects (2026-10-26, branch `feat/projects-unified-43`)

Ticket #43 (owner decision of 2026-10-26). Module: `brain-assist/assist/work_folders.py`. Every ERI Work project
(a project of a work space, mem0-api `brain_projects`, §51) has **exactly one** chat folder in ERI Chat, kept aligned
with it; its links are ERI Work's. Personal chat folders stay ERI Chat's, and one can become a project.

### 98.1 One project, one chat folder

- The link is the existing `history.projects` row of §54.3: `owner` = the space's work scope, `space_id`,
  `brain_project_id` (unique per owner, `ux_projects_brain`). No migration.
- **Sync** (`sync_space`): every project the person reads in the space gets its folder (created with the project's
  name); the folder's name follows the project's; its `archived` follows `status == "archived"` (both ways); a folder
  whose project is gone (deleted, or moved away without it) is archived. **Nothing is deleted, no chat is touched.**
  «Gone» is concluded only by a person who reads the whole space (`project_scope: all`).
- **When**: before `GET /v1/history/spaces/projects` (each work reach) and `GET /v1/history/projects` in a work
  space; at most once per `WORK_FOLDERS_SYNC_TTL_S` (default 30 s) per (space, person). `POST`/`PATCH
  /v1/app/spaces/{id}/projects` drop the throttle, so a project created in ERI Work shows its folder at the next
  listing. mem0-api unreachable: the listing answers as before.
- The folder's colour follows the project's (§98.10); a server whose projects have no `color` key leaves it alone.
- Log line `work folders: space=… by=… created=… renamed=… recolored=… archived=… unarchived=…` (ids and counts,
  never names).

### 98.2 The one-time reconciliation

- At startup, in the background (after 5 s, retried after 30 s and 120 s): for each work space of every active
  person, one sync by a person who reads the whole space (owner/admin first), else by each member for their
  projects. Idempotent.
- Marker `work_folders_reconciled.json` next to the history store (`WORK_FOLDERS_MARKER`), written only when every
  person's spaces were read. `WORK_FOLDERS_RECONCILE`: `once` (default) | `always` | `off`.
- Command: `python -m assist.work_folders` (dry run, prints the counts) and `--apply`.

### 98.3 Managed folders (read-only in ERI Chat)

- The folder JSON adds `managed: true` (work folders only; personal folders are unchanged).
- `PATCH /v1/history/projects/{id}` changing `name`, `color`, `archived` or `knowledge_folders` →
  `403 history.project_managed`; the same value re-sent by a whole form is accepted and ignored.
  `description`, `instructions`, `icon`, `default_agent_id` stay editable.
- `DELETE /v1/history/projects/{id}` → `403 history.project_managed` (archive or delete the project instead).
- The project's links (repos, `code_path`, Nextcloud and ERI Note folders, graph, tickets, §51, §52, §62) are
  changed only in ERI Work (dashboard Progetti or the Lavoro project page).

### 98.4 «Trasforma in progetto ERI Work»

`POST /v1/history/projects/{id}/convert` `{target_space_id, dry_run = true, share_chats = false, plan_id?}`, for
a person in the personal context.

| Error | When |
|---|---|
| `404 spaces.disabled` | `SPACES_ENABLED` off |
| `422 history.personal_only` | sent with `X-Brain-Space` |
| `403 move.person_only` | a service credential |
| `404 history.project_not_found` | not the caller's own personal folder |
| `409 history.system_project` | a system folder |
| `404 space.not_found` / `403 move.forbidden` | the target is not a work space of the person / they are not its owner or admin |

- **Folder not linked yet** — dry run: `{folder, target, counts {chat_folders, chats, knowledge_folders},
  blockers: {}, creates_project: true, options, plan_id: "cv_…"}`, nothing written. Commit with that `plan_id`
  (`409 convert.plan_changed` with the fresh preview in `convert` otherwise):
  1. a project of the person's personal space is created (the folder's name and description; slug from the name,
     `-2`…`-9` when taken);
  2. the folder is linked to it (§54.3);
  3. the §57 move into the target runs (dry run, then commit with its plan).
- **Folder already linked** to a personal project (a step 3 that was blocked, or §57.6): the dry run is the §57
  preview (`creates_project: false`, its `plan_id`), the commit the §57 move.
- So blockers (`409 move.blocked`), private/shared chats (`share_chats`), resumability and the way back are those
  of §57. A blocked move leaves the folder linked to its new personal project; fixing the blocker and asking again
  continues from there.
- After the move the folder is the project's managed chat folder (§98.3). Its `knowledge_folders` stay on it,
  read with the person's account as in §95.2.
- Side effect: in the primary user's personal space the new project is mirrored in the legacy registry (§51) and
  keeps its `legacy_slug` after the move (§57.3).

### 98.5 Clients

- **Dashboard**: a managed folder's form shows name and colour read-only, its folders as a list, the note
  `tab.chat.project.managed_note`, no «Elimina»; the folder panel of its page is read-only.
- **ERI Chat (Android, `app-chat`)**:
  - «Progetti» has two sections, «Progetti di lavoro» (managed folders, plus — on an older server — work projects
    without a folder yet) and «Cartelle mie» (personal folders, system ones last). No space is shown, except as a
    small label when the person's projects live in two or more work spaces (§95.10).
  - Opening a work project shows **only «Chat» and «Impostazioni»** (§98.12; ERI Chat stays a chat): Chat (its
    chats and «Nuova chat»); Impostazioni (name and colour, read-only, and «Apri in ERI Work»). Codice,
    Architettura, Ticket and Cartelle live in ERI Work: the ERI Brain app's Lavoro shell and the dashboard.
  - A personal folder keeps its page (edit, Nextcloud/server folders) plus «Trasforma in progetto ERI Work»:
    a dialog (target space only when there are two or more the person administers; «Condividi le chat con il
    progetto»; the dry run's chat count and blockers), then the commit with the preview's `plan_id`.

### 98.6 Not in this change

- ~~«Unisci a un progetto»~~ and ~~the work project's folders in the turn's retrieval~~: done in §98.8–§98.9
  (owner decisions of 2026-10-26, «ok consigli»).
- The duplicate row left in the legacy registry after «Trasforma» (§98.4, side effect) stays as it is (owner decision).

### 98.7 Tests

brain-assist `tests/test_work_folders.py` (plan, sync on both listings, idempotence, rename/archive/gone, a
project-scoped member archives nothing, a stranger sees and creates nothing, managed PATCH/DELETE, personal folders
unchanged, mem0-api down, reconciliation dry run/apply/again, marker, unreachable) and
`tests/test_work_folders_convert.py` (dry run writes nothing, commit links and moves the folder and its chats
private to the author, stale plan, slug retry, member/stranger/other person/system folder/work context/flag off).
Android: `core:network` `ConvertAndArchitectureTest`; `app-chat` `WorkProjectModelTest` (PR CI and «Mergia»,
folders, the two sections, convert targets), `WorkProjectViewModelTest` (lazy tabs, merge outcome, project switch),
`HistoryViewModelTest` (convert preview, commit with the plan id, error).

### 98.8 A chat of a work project searches the project's folders (2026-10-26, branch `feat/projects-43-followup`)

Owner decision 2: when ERI searches files in a chat of an ERI Work project, it uses the project's linked folders.

- `project_folders.for_turn`: for a managed chat folder (§98.3) the project's links are read as the person
  (`brain.space_projects`, cached `WORK_LINKS_TTL_S`, default 60 s, per space and person; mem0-api unreachable →
  the folder's own folders as before):
  - `nextcloud_folder` → a Nextcloud folder of the turn, read with the **space's** Nextcloud account (its scope's
    connector, no fallback root — the rule of §62); a space without its own account drops them;
  - `code_path` → the server folder `/<root>/<name>`, where `<root>` is `PROJECT_FOLDER_CODE_ROOT` (default
    `projects`), one of `PROJECT_FOLDER_LOCAL_ROOTS`; still only for the people of `PROJECT_FOLDER_LOCAL_USERS`
    (§21.10).
- The project's folders come first, then the chat folder's and the conversation's own (§21.11). A turn reads ONE
  Nextcloud account: when the project's Nextcloud folders are used, the chat folder's and the conversation's
  Nextcloud folders (the person's account) are left out of that turn.
- Personal folders and work folders without links: unchanged.

### 98.9 «Unisci a un progetto» (2026-10-26, branch `feat/projects-43-followup`)

Owner decision 1. Module `brain-assist/assist/work_merge.py`.
`POST /v1/history/projects/{id}/merge` `{target_space_id, target_project_id, dry_run = true, share_chats = false,
plan_id?}`: one of the person's personal folders goes into an existing ERI Work project.

- Same checks and error codes as «Trasforma» (§98.4: personal context, a person, own personal user folder, a work
  space the person administers); plus `404 project.not_found` (not a project the person reads there), `409
  merge.project_archived`, `409 merge.no_folder` (the project's chat folder could not be ensured, §98.1).
- **What moves** into the project's managed chat folder: the folder's chats (private to their author unless
  `share_chats`), their ERI Code sessions (filed under the project), artifacts, ended follow-ups, the schedules
  writing into them (principal rebuilt for the space); their open end-of-conversation episodes are closed
  (`moved`) — the row rules of §57. The personal folder is then **archived** (never deleted; no chat is deleted).
- **What is added to the project, never overwritten**: the folder's instructions, appended to the project's under a
  heading `## <folder name>` (skipped when the project already has that block: a re-run adds nothing; over 8000
  characters → blocker `instructions_too_long`); its linked folders as project links — a Nextcloud folder as
  `nextcloud_folder` (same path, read with the space's account, §98.8), a server folder `/<code root>/<name>` as
  `code_path`; an existing link is skipped (`already_linked`), another server folder too (`not_a_code_folder`).
  The preview lists them all.
- **Preview first**: the dry run answers `{folder, target, project, chat_folder_id, counts, blockers, adds
  {instructions, links, skipped}, options, plan_id: "mg_…"}` and writes nothing. The commit needs that `plan_id`
  (`409 merge.plan_changed` with the fresh preview in `merge`); blockers (an open ERI Code session, a turn being
  answered, a pending approval, an active follow-up or schedule run, a memory being distilled,
  `instructions_too_long`) → `409 move.blocked` with the preview, nothing written.
- Commit order: instructions, links (mem0-api as the person, `PATCH`/`POST /v1/internal/spaces/{id}/projects/{pid}…`;
  a refusal stops before any chat moves), then the SQLite rows, then the throttle of §98.1 is dropped.
- Clients: ERI Chat (Android) — «Unisci a un progetto» on a personal folder's page, a dialog listing the work
  projects of the spaces the person administers, the share switch, the preview (chats, instructions, links,
  skipped, blockers), then the commit. The dashboard has no «Trasforma» action, so no «Unisci» either.

### 98.10 Project colour (2026-10-26, branch `feat/projects-43-followup`)

Owner decision 3. ERI Work projects have a colour, chosen in ERI Work; the chat folder follows it.

- mem0-api migration `0012_project_color` (one nullable `brain_projects.color text`, metadata-only, idempotent;
  rollback `rollback/0012_project_color.sql`), applied at startup like `0009`/`0011` (read-only probe first).
- `POST`/`PATCH /v1/spaces/{id}/projects[/{pid}]` take `color` (`#rrggbb`, stored lowercase; `""` clears it on
  PATCH; `422 project.bad_color`; `503 project.color_unavailable` while the column is missing); the project JSON
  carries `color`. New internal route `PATCH /v1/internal/spaces/{id}/projects/{pid}?as_user=` (the same rules, as
  the person; used by §98.9).
- The sync of §98.1 sets the managed folder's colour from the project (create and update, `recolored` in the
  counts); the folder's colour stays read-only in ERI Chat (§98.3).
- Clients: dashboard Progetti — a colour control in the project page header for whoever may manage projects, and
  the project badge in that colour; ERI Chat (Android) — the colour is shown read-only in the «Impostazioni» tab
  (§98.12); it is chosen in ERI Work.

### 98.11 Tests of §98.8–§98.10

brain-assist `tests/test_project_folders_work_links.py` (space account, no space account, `code_path` for an
allowed person only, personal folder untouched, mem0-api down, cache), `tests/test_work_merge.py` (dry run, commit,
instructions appended once, links added/skipped, stale plan, blockers, permissions) and the colour cases of
`tests/test_work_folders.py`; mem0-api colour and internal PATCH tests; `packages/brain_core/db/
test_project_color_migration.py`; dashboard `projectColor`; Android `HistoryViewModelTest` (merge),
`WorkProjectModelTest` (merge targets, colours), `WorkProjectViewModelTest` (colour), `ConvertAndArchitectureTest`
(merge JSON, `HubProject.color`).

### 98.12 ERI Chat stays a chat; the project page lives in ERI Work (2026-10-26, branch `fix/chat-only-work-in-brain`)

Owner correction on ticket #43: the project page of §98.5 does not belong in ERI Chat.

- **ERI Chat** (`app-chat`): a work project's page has exactly two tabs, «Chat» and «Impostazioni». Impostazioni
  shows name and colour read-only and «Apri in ERI Work», which opens `brain://work/<space>/projects/<project>`
  in the ERI Brain app (`BrainRoute.WorkProject`) or, without it, the dashboard at
  `<server>/?space=<space>&project=<project>`. `WorkProjectViewModel`/`WorkProjectSource` and the Codice,
  Architettura, Ticket and Cartelle tabs are removed. Personal folders are unchanged («Trasforma», «Unisci»,
  Nextcloud/server folders).
- **ERI Work** — ERI Brain's Lavoro project page: Panoramica · Ticket · Codice · Architettura · Note · Documenti ·
  Chat · Membri, as the dashboard. Codice adds per-PR CI and «Mergia» (`POST /v1/code/sessions/{id}/merge`,
  approval on the phone, §97.4) and the local `code_path` folders; Architettura shows the sandboxed viewer of
  `…/architecture/render` in a locked WebView. The pure rules (`PrRow`, `prRows`, `localFolders`, `folderRows`,
  colours, `archNotice`, the links) are in `core:network` `WorkProjectRules`.
- The dashboard opens `?space=<ws>&project=<pr>` on that project's page.
- **Architettura without docker-compose**: at level `services` the generator (`eri-coding-mcp/architecture.py`)
  falls back to the code graph's modules with `fallback: "code_graph"` (passed through by brain-assist); with no
  graph either the reason is `no_graph`. Clients never show a reason code: «Il grafo del codice di questo progetto
  non è ancora pronto: si aggiorna stanotte.» and the other friendly sentences.
- Tests: `tests/test_architecture_diagram.py` (fallback, no graph, compose without fallback), brain-assist
  `test_work_hub.py` and `test_code_architecture_tool.py` (fallback passed through and noted); `core:network`
  `WorkProjectRulesTest`, `WorkTest` (`BrainRoute.WorkProject`); `app-chat` `WorkProjectModelTest` (only Chat and
  Impostazioni, `workRef`); `androidApp` `WorkShellTest` (every dashboard section); dashboard `projectLink`.

