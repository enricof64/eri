## 813. Tasks and tickets in one view (2026-12-02, branch `items-view`)

One read-only list of the person's tasks and tickets («Tutto» / «All»), and a `project_id` on a task. Storage is NOT
unified: a task stays a VTODO on the person's own task store, a ticket stays a row of its work space. Decisions of the
owner: (1) a task filed under a shared work project STAYS PERSONAL (only its owner sees it) until the owner explicitly
shares; (2) a promoted task would be hidden, not deleted (promotion is a later PR); (3) a base project (no code base) has
only tasks, tickets come with a linked code base or tracker.

### 813.1 Contract

* `GET /v1/items?type=task|ticket&project=&due=&assignee=&status=open|done|all&q=&limit=` (brain-assist, Bearer
  `sbmcp_*`) → `{items, total, truncated, partial: [{space_id, error}], tasks_available}`. Ids are `task:<ref>` and
  `ticket:<tk_id>`. `project` is a `brain_projects.id` (or its key). `due`: `today|overdue|week|none|YYYY-MM-DD|day..day`
  (a due DAY is overdue from the next day, as `service.is_overdue`). `assignee`: `me|none|<user>`; a task nobody is
  assigned to is the caller's own, so it matches `me`; a ticket needs to be assigned to match. Sorted by due (no date
  last), then priority, then last update. Sub-tasks are part of their parent and not listed.
* Tasks come from the caller's own store; tickets come from mem0-api AS the caller (its membership rules decide), only
  from the caller's work spaces. A space that does not answer is named in `partial`, never a 5xx; with no task store
  linked `tasks_available` is false and the tickets still come. A project filter on a base project does not even ask for
  tickets; on an unknown project 404 `items.project_not_found` (503 when a space was down and absence cannot be proved).
* `GET /v1/items/projects` → the projects the caller may file a task under, with `capabilities: {tasks, tickets}`
  (`project_capabilities`, the one definition: `tickets` only with a code base or a tracker link).
* `GET /v1/internal/items[/projects]?user_id=` (internal token) is the same for mem0-api, which proxies
  `GET /v1/items` and `/v1/items/projects` for the dashboard (`require_writable_user`: tasks are personal).
* `project_id` on a task: `X-ERI-PROJECT` on the VTODO (an attribute: other CalDAV clients keep it, no migration), in
  `Task.to_json`, the sync payload, the internal task routes and mem0-api's task models. Writes are validated: the
  project must exist, be active and be visible to the caller (an unknown and an invisible one answer alike: 422
  `tasks.project_not_found`; 503 `tasks.project_unavailable` when mem0-api cannot be asked). A task of a SHARED list cannot
  carry one (422 `tasks.project_shared_list`: the other members read that VTODO, so it would stop being personal).
  `null` clears it. A project that later disappears keeps the id on the task; the view answers `project: null` +
  `project_missing: true` (only when every space answered).
* Apps (`core/tasks`, Android and iOS): «Tutto» is a drawer entry. Tasks are the phone's own copy (ctag sync, readable and
  filterable offline); tickets are the last good `GET /v1/items?type=ticket` kept in the store's meta, marked «not
  updated since …» when the network is away. A ticket opens in ERI Brain through its `brain://work/…` link; a task opens
  its detail, whose editor has a «Project» field (works offline, queued in the outbox). If the server refuses a project
  on replay, the project goes back to what the server had and the task's other edits still go through (no stuck queue).
  The web Task tab has the same union as the first entry of its lists column and a project field in the edit modal.

### 813.2 Tests and what is verified

`brain-assist/tests/test_items_view.py` (union, ids, order, filters, partial spaces, base project, lost project, no task
store, auth, project validation, shared list, VTODO round trip and clearing, foreign `X-` properties kept),
`mem0-api/tests/test_tasks_own_store.py` (proxy), `core/tasks` `ItemsViewTest`, `ItemsViewModelTest`, `TaskProjectTest`
(wire, merge, offline outbox, refused project), `mem0-dashboard/tests/task-model.test.mjs`. All fixtures: no production
Nextcloud or ticket table was read or written. iOS was not built here (the Mac has no Java for `ios-verify-all`): the
shared Kotlin is compiled and tested on Android, the iOS app only reuses it through `TasksApp`.

### 813.3 The project's «Tasks» section (step A, 2026-12-02)

Every project that has a Brain project id (`brain_projects.id`) shows the caller's OWN open tasks filed under it, a tick to
finish one and a field that files a new task there (`project_id` set). Same on four surfaces, one piece each:
Chat project page (Android `ProjectPageLayout`, iOS `ProjectsArea`), Work project home (`ProjectOverview`), web Work project
home (`progetti.js`) and web Chat project page (`project-page.js`). Android/iOS share `core/tasks`
`ProjectTasks` + `ProjectTasksSection` (the hosts only hand over a `ProjectTasksRemote` over `TasksApi`); the web shares
`js/work/project-tasks.js`. No new route: `GET /v1/items?type=task&project=` lists, `POST /v1/tasks` creates in the default
list with `project_id`, `PATCH /v1/tasks/lists/{list}/tasks/{id}` (apps) or `/v1/tasks/{ref}` (web) ticks it. The item
row now also carries `task_id` (the native id the app route needs). The section is online only (the offline copy is ERI
Task); a failure is one quiet line with a retry. The tasks stay personal in a shared project and the section says so. A
base project (no code base) shows this section only; the tickets come with the code base (`project_capabilities`).

Not done on purpose: promotion/demotion (a later PR), any write through `/v1/items`, and the Vikunja leftovers.
