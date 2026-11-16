## 57. Spaces, Phase 1 PR 10: moving a project to another space (2026-10-15, branch `feat/spaces-p1-move`)

[Design](../../design/spaces-and-work.md) §2.8 M5, §3.5, §3.7, §9.1 PR 10; owner decision 11. Modules:
`mem0-api/project_move.py` (Postgres) and `brain-assist/assist/project_move.py` (the SQLite stores and the
orchestration). Clients: «Sposta in…» in the dashboard (Sistema → Spazi and the chat's project page).

A project moves from one space to another with everything tagged with it: from Personal into «Lavoro», back,
or between two work spaces. **With `SPACES_ENABLED` off nothing changes**: the route answers `404
spaces.disabled`, and the personal golden files (§53.4, §54.9, §55.8) are unchanged.

### 57.1 Who

An **owner or admin of the source space and of the target space**. A personal space's owner is its person,
so a person moves their own projects; a server administrator who is not such a member of both cannot.
mem0-api decides, as the person: a stranger gets `404 space.not_found` (no oracle), a plain or
project-scoped member `403 move.forbidden`.

### 57.2 The route (brain-assist)

`POST /v1/spaces/{space_id}/projects/{project_id}/move` `{target_space_id, dry_run = true, share_chats =
false, plan_id?}` — for the apps and, through nginx (`/assist/v1/spaces/<space>/projects/<pr_…>/move`),
for the dashboard. It acts for the **person**, whatever `X-Brain-Space` the client sends; a service
credential gets `403 move.person_only`.

- **Dry run** (default) answers `{project, source, target, counts, blockers, options, pending, reverses,
  plan_id}` and writes nothing. `counts`, per kind:

  | Key | What |
  |---|---|
  | `memories`, `journal`, `coding_journal` | memories of the source space's scope whose `project` (or `metadata.project`) is the slug, by `type` |
  | `labels` | memories with the slug among their `tags` but no `project` key |
  | `left_behind` | tagged memories of a household group or of an agent scope: they **stay** |
  | `links`, `repo_links`, `legacy_registry`, `project_members` | attachments (they ride with the project), the legacy registry row (stays), project members of a work source (removed) |
  | `chat_folders`, `chats`, `chats_shared`, `chats_private` | the project's chat folder and its chats (and the chats of its ERI Code sessions) |
  | `code_sessions`, `artifacts`, `schedules`, `followups`, `memory_episodes_closed` | ERI Code sessions, the artifacts of those chats, schedules bound to the project or writing into its chats, ended follow-ups, open end-of-conversation memory episodes |
  | `agent_memory_sessions` | agentmemory sessions of the project's folder in the person's namespace — counted when reachable (`CODE_AGENTMEMORY_URL`, ERI Code owners), else `null`; never moved |

- **Commit** (`dry_run: false`) needs the dry run's `plan_id`: if anything counted changed meanwhile, `409
  move.plan_changed` (the new preview in `move`). Anything in `blockers` → `409 move.blocked` (the preview
  in `move`), nothing written.
- Errors: `409 project.slug_taken` / `project.key_taken` (the target already uses the slug or the key),
  `422 move.same_space`, `409 move.in_progress` (an unfinished move of the project to another space).

### 57.3 What moves, and how

- **Postgres** (one transaction): `brain_projects.space_id` (the links follow, keyed by the project id); the
  memories counted above get `payload.user_id` = the target's scope — **nothing else of the row changes**
  (text, vector, hash, tags, the project key), so search in the target finds them by the scope it filters on
  and the source no longer does; `mem_graph_cache.user_id` follows (the per-scope graph snapshots are rebuilt
  from the memories at their next refresh); the project members of a work source are removed. The **move
  record** `brain_project_moves` (created on first use) keeps every memory id moved and the members removed;
  `project.move.out` / `project.move.in` audit rows go to both spaces (names and counts only).
- **SQLite** (each store in one transaction): the chat folder (`owner`, `space_id`), its chats and those of
  the project's ERI Code sessions (`owner`, `space_id`, `author`, `visibility`; a session's chat is filed in
  the project's folder in a work space), the sessions (`owner`, `space_id`, `project_id`, `author`,
  `visibility`, `project_slug`; in the personal space these are found by the project's slug, code-path,
  graph and repository names), their artifacts, ended follow-ups, schedules (`owner`, `space_id`,
  `project_id`, `run_as` and the stored principal rebuilt for the new space). Open memory episodes of the
  moved chats are closed (`moved`): nothing of a moved chat is distilled afterwards, in either space.
- **Chats into a work space** arrive `private` to their author unless `share_chats` is set — they were
  written for one person. In the other direction a chat keeps its author as owner.
- **Never moved**: memories of a household group or an agent scope; agentmemory sessions (agentmemory has
  no way to change a session's namespace; a work session never reads the owner's lessons, §55.4);
  background tasks and notifications (logs of work done); eri-rag documents (their connector owns them);
  the legacy `projects` row (older images read it). While a project with a legacy slug is outside the
  primary user's personal space, its edits no longer write the legacy registry; they do again once it is
  back.

### 57.4 Fail-closed: what blocks a move (`blockers`)

| Key | Why |
|---|---|
| `foreign_content` | a chat, ERI Code session or schedule whose author would not be a member of the target (for a personal target: anybody but the mover). A colleague's work chat is never carried into someone's personal space, and cannot stay behind in a space its project left. |
| `code_open` | an ERI Code session not finished: code-runner keeps the space it was started in (its tools, its graph), so only closed sessions move |
| `running_turns`, `pending_approvals`, `active_followups`, `running_schedules`, `busy_memory` | work in flight on the project's chats |

### 57.5 Resumable and reversible

mem0-api's internal route `POST /v1/internal/spaces/{id}/projects/{pid}/move?as_user=` `{target_space_id,
phase, move_id?, plan_id?, options?, assist?}` (service credential, applies the person's rights) has five
phases: `plan`, `begin` (the record, `started`; an unfinished one is handed back), `apply` (the Postgres
transaction, `pg_done`; a no-op afterwards), `finish` (`done`, audit), `cancel` (only while `started`). A
partial unique index allows one unfinished move per project. brain-assist saves the rows it will change
under the move id (`PROJECT_MOVES_STORE`, default `project_moves.sqlite` next to the history) **before**
anything is applied; every update sets fixed values on fixed ids. Running the same move again after a
crash finishes it (the preview shows `pending`). `GET /v1/internal/spaces/{id}/projects/{pid}/moves?as_user=`
lists the record.

Moving the project back is the same operation in the other direction: `reverses` names the move it undoes,
and every row that move changed and nobody touched since gets back exactly what it had (memories by scope,
SQLite rows from the saved before-values, project members restored if still project-scoped members of the
target). Personal → work → personal returns identical rows.

### 57.6 Clients

- **Dashboard**: «Sposta in…» on the projects of Sistema → Spazi (a new «I tuoi progetti personali»
  section, and each work space's projects) and on a chat project page whose folder is linked to a project
  (§54.3); offered only towards spaces the person administers. The dialog shows the dry run (what moves, what
  stays, what blocks), the private/shared choice for personal chats going to a work space, then confirms
  with the plan id. Strings in `tab.sistema.spazi.move.*` (it, en).
- **Linking a personal chat folder to its project** (design §2.8 M4, the `PATCH /v1/history/projects/{id}
  {brain_project_id}` of §54.3): a «Progetto» select in the folder's form, in the personal space with the
  flag on. Only a linked folder's chats move with the project.
- **Android**: not in this PR — the app's Spazi page lists no personal projects and has no dialog of this
  kind yet; a move is a rare, deliberate operation, done from the dashboard.

### 57.7 Tests and rehearsal

- mem0-api: `tests/test_project_move.py` (in-memory doubles) and `tests/pg_move_check.py` (the same
  scenarios on real Postgres, `move_harness.py`): permissions both ways, move and back with identical
  memories, leak test on the resolver (Personal reaches none of the moved memories, a work member all),
  audit on both sides, a crash inside `apply` writes nothing, resume, cancel, slug conflict, project members
  dropped and restored, legacy registry paused.
- brain-assist: `tests/test_project_move.py` — dry run writes nothing; leak tests over the history API
  (Personal lists none of the moved chats, a member sees shared ones, a private one only its author, a
  stranger gets 404); move back byte-identical; resume after a crash between the two halves; blockers;
  stale plan; other people; flag off.
- Rehearsed on throwaway copies of a production install (counts and hashes only): every personal project
  moved into a new work space and back; memories, graph cache, projects, links and the legacy registry
  identical afterwards; on the SQLite copies a linked chat folder with its chats and an ERI Code session
  moved and came back identical.

