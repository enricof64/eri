## 36. Tasks — ERI Task on CalDAV, behind a TaskBackend (2026-10-13, branch `feat/eri-task`)

Decision and evidence: [docs/adr/0001-eri-task-backbone.md](../../adr/0001-eri-task-backbone.md).
Code: `assist/tasks/` (model, iCalendar codec, VTODO mapping, recurrence, CalDAV and Vikunja
adapters, resolution, service, routes, NL fallback). Tests: `tests/test_tasks_*.py` with a fake
Nextcloud (`tests/fake_caldav.py`) and a mocked Vikunja.

### 36.1 Which store (per person, never by name)
`tasks.resolve`: (1) the person's `tasks` connector (`backend` = a registered store slug (§36.12; `caldav`, `vikunja`) or empty; CalDAV
url/user/app-password optional, default list name, Vikunja url+token); (2) CalDAV with the
`tasks`, else `caldav`, else `nextcloud` connector credentials; (3) nothing → `not_linked`.
The legacy path (install's primary user → the single Vikunja account through mem0-api,
`TASKS_LEGACY_VIKUNJA`, backend `vikunja-legacy`) was removed on 2026-10-13, after the migration. Cached 60 s. Shared accounts
(`family`) never borrow somebody's Nextcloud.

### 36.2 Model
`{id, list_id, uid, ref, title, notes, done, completed_at, due, start, priority (0 none–3 high),
labels[], parent_uid, rrule, reminders[{at}|{before_min}], position, etag, created, modified}`.
`due`/`start`: `YYYY-MM-DD` (a day) or ISO with offset. `ref` = first 6 hex of
sha1(`list_id/id`): the handle shown by tools and sent by the app («Chiedi a ERI»).
VTODO mapping: see `vtodo.py` (CATEGORIES, RELATED-TO;RELTYPE=PARENT, VALARM TRIGGER;RELATED=END
or VALUE=DATE-TIME, RRULE (+DTSTART), PRIORITY 1/5/9, X-APPLE-SORT-ORDER). Unknown properties are
preserved on every update.

### 36.3 API (Bearer `sbmcp_*`, always the token's own user)
| Method and path | |
|---|---|
| `GET /v1/tasks/status` | `{configured, backend: <store slug>\|null, reason, user_id, capabilities}` |
| `GET /v1/tasks/lists` | `{lists: [{id, name, color, ctag, readonly, shared, owner, shared_out}], default_list_id}` |
| `POST /v1/tasks/lists` · `PATCH /v1/tasks/lists/{id}` | create `{name, color?}` / rename, recolor |
| `DELETE /v1/tasks/lists/{id}` | delete a list and its tasks (204) — own lists only: a list shared WITH me → 403 `tasks.not_owner` (its owner decides); its pending shares are dropped (§36.10) |
| `/v1/tasks/shopping/*` | the Mealie shopping list (§36.10) |
| `GET /v1/tasks/sync?known=<id>:<ctag>,…` | `{lists, changed: {list_id: [tasks]}, default_list_id, backend, errors?}` — full task set of every list whose ctag moved |
| `GET/POST /v1/tasks/lists/{id}/tasks` | list / create (201, `ETag`) |
| `POST /v1/tasks` | create in `list_id` (body) or the default list |
| `GET/PATCH/DELETE /v1/tasks/lists/{id}/tasks/{task_id}` | partial update / delete with `If-Match`; **412 `tasks.conflict` + `task`** (server version). `done: true` on a recurring task → next occurrence |
| `POST …/tasks/{task_id}/move` | `{list_id}`: recreated there (same UID), deleted here |
| `GET /v1/tasks/lists/{id}/shares` | `{shares: [{principal, display, write, user_id}], people: [{user_id, display_name, shareable}]}` |
| `PUT/DELETE /v1/tasks/lists/{id}/shares/{user_id}` | share `{write, when_linked?}` with another human of the install (their account on the SAME Nextcloud, from their connectors; `when_linked` → pending, §36.9) |
| `GET /v1/tasks/people` · `POST /v1/tasks/shared-lists` · `PUT /v1/tasks/lists/{id}/notify` · `GET /v1/tasks/assigned` | shared lists for a household (§36.9) |
| `POST /v1/tasks/parse` | `{text, lang?, now?, lists?, labels?}` → `{title, due, list, labels, priority, rrule, reminders, source: "llm"}` (server fallback of the phone's parser) |

Errors: 503 `tasks.not_configured`, 404 `tasks.not_found`, 412 `tasks.conflict`, 403
`tasks.read_only`, 409 `tasks.share_target_unlinked`, 501 `tasks.unsupported` (e.g. sharing on
Vikunja), 502 `tasks.provider_error`, 504 `tasks.timeout`, 422 `tasks.invalid`.

### 36.4 Other modules
`tasks.service.create_for(user_id, title, **fields)` (ERI Health reminders, agents),
`service.summary(user_id)` (the brief: `jobs._with_own_tasks` replaces mem0-api's numbers when
the person has a store), `calls._open_tasks` (caller card), ERI Health's `terapia_pianifica`
(task in the person's store). The `/v1/app/tasks` routes of the ERI Brain app and of the chat
app's share sheet read the same store (§1.2).

### 36.5 Quick add
The phone parses first (offline, it/en: dates, times, `#list`/`#label`, `@label`, `!alta`,
`ogni …`); `/v1/tasks/parse` only when words are left. The model's output is validated like a
client write; an unknown list is dropped. Since the redesign (2026-10-14, branch
`feat/redesign-task`) a bare `!` and the word «urgente» mean high priority (3), and the app shows
what it understood as chips above the field while typing.

### 36.6 Tools
`task_list` (list/query/when filters, `[ref]` per task), `task_add` (time, list, priority, labels,
repeat, reminder, `parent` = subtask), `task_update` (`id` = ref; done moves recurring tasks).
Not linked → a sentence, not an error.

### 36.7 Deploy
1. Redeploy mem0-api (new `tasks` connector in the catalog) and brain-assist (historical: the
   primary user stayed on the legacy Vikunja until step 3; that path is gone, §36.11).
2. Link Nextcloud (app password) for each person in *Moduli collegati*.
3. Migration (`assist/tasks/migrate.py`, never deletes Vikunja data):
   - dry run: `docker exec -e VIKUNJA_TOKEN=… brain-assist python -m assist.tasks.migrate
     --user <id> --vikunja-url <url>` — prints what would be copied (project → list, created
     if missing) and writes nothing (until 2026-10-13 the legacy account through mem0-api was
     the default source; now the URL and token are always given);
   - pick the target lists: `--map "Inbox=Task"` sends a project to an existing list;
   - apply: same command with `--apply`; idempotent (UID `vikunja-<id>@<host>`: a second run
     only adds what is new); the token always in the environment (never on the command line);
   - then switch: `TASKS_LEGACY_VIKUNJA=0` on brain-assist used to do it; the variable no
     longer exists since 2026-10-13.
   Mapped: labels → CATEGORIES, due/start, reminders, priority, repeat (DAILY/WEEKLY/MONTHLY/
   YEARLY), done + completion time, subtasks → RELATED-TO, position. Not mapped: comments,
   attachments, assignees, Kanban buckets.

### 36.8 App (ERI Task, `apps/brain-android/app-tasks`)
`io.github.enricof64.eri.tasks` (name from `-Pbrain.tasks.appName`, default «ERI Task»), same onboarding,
design system and signing key as the other apps. Local SQLite is the source of truth; sync =
push (POST with the phone's UID, `move`, PATCH of changed fields with `If-Match`, DELETE with
`If-Match`) then `/v1/tasks/sync` with the known ctags; foreground poll every 30 s, WorkManager
after edits and every 30 min. Conflicts: three-way merge per field (completed wins, labels as
sets, notes never lost, otherwise the phone wins). NL quick add on the phone (it/en), `/parse`
only for leftovers. Reminders are local alarms (exact when allowed). «Chiedi a ERI» opens ERI
Chat with a draft naming the task's `ref`. Widget «Oggi» (Glance). CI: `android-tasks-apk.yml`,
artifact `eri-task-debug`, file `eri-task-<ver>-debug.apk`; published under `<server>/app/eri-task/`.
Details: `apps/brain-android/docs/eri-note-and-task.md`, «ERI Task». Redesign v1 (2026-10-14, branch
`feat/redesign-task`): master design system, detail sheet (sub-steps, «Domani»), sticky quick-add
bar with live chips and the dictation orb, Spesa as aisle tiles; no API change.

### 36.9 Shared lists for a household (2026-10-13, branch `feat/shared-task-lists`)
Code: `assist/tasks/shared.py` (+ `service`, `routes`, `tools`, `vtodo`); tests
`tests/test_tasks_shared.py`. Generic for any household: people come from the user registry
(humans only — never the shared account, agents, the secretary) and from THEIR connectors; no
names in code. Everything acts for the caller.

- **Identity.** A shared list is a Nextcloud calendar shared natively (`oc:share`). A sharee sees
  `<uri>_shared_by_<owner>`; `key` = sha1(server | owner | uri)[:16] is the same list in every
  member's app (and keys the stores below).
- **Members** (`members` on every shared list in `/lists` and `/sync`:
  `[{user_id, display_name, initials, owner, write, pending}]`): the owner + the shares of the
  OWNER's calendar (read with the owner's connector: only the owner sees the full share list),
  mapped back to users through their CalDAV accounts on the same server; plus pending shares.
  Cached 5 min.
- **Household list** — `POST /v1/tasks/shared-lists` `{name, members: [user_id], color?, owner?,
  write?: true, notify?: false}` («Crea lista condivisa», Settings of ERI Task): the list is made
  in the owner's store (default the caller; somebody else as owner: admins only) and shared
  write-enabled with every member in one step → `{list, members: [{user_id, status:
  owner|shared|pending}]}`. A member with no Nextcloud linked yet gets a **pending share**
  (`/data/tasks_shared.sqlite`, `TASKS_SHARED_STORE`), applied with the owner's connector as soon
  as theirs exists: at once when they open ERI Task (`/status`, `/lists`, `/sync`), otherwise by
  the worker every 5 minutes. The share screen does the same per person: `PUT
  …/shares/{user_id}` `{write, when_linked: true}` → 202 `pending`; `GET …/shares` lists
  `pending`; `DELETE` drops a pending share. `GET /v1/tasks/people` → `{me: {user_id, is_admin,
  can_share}, people: [{user_id, display_name, initials, linked}]}`.
- **Who did what.** `created_by`, `completed_by`, `assigned_to` (ERI user ids) on every
  task, stored as `X-ERI-CREATED-BY`, `X-ERI-COMPLETED-BY`, `X-ERI-ASSIGNEE` on the VTODO: other
  CalDAV clients ignore and keep them. Not ATTENDEE: on Nextcloud that would send iMIP
  invitations. `completed_by` is read only while the task is done (a client that reopens it
  without knowing the property → nobody completed it). Written by ERI (app, tools, agents) on
  CalDAV; never sent by clients except `assigned_to`.
- **Assignment.** `assigned_to` (PATCH/POST) must be the caller or an active member of THAT shared
  list (422 `tasks.invalid_assignee`); `null` clears it. `GET /v1/tasks/assigned` = my open
  assigned tasks. The brief: tasks assigned to somebody else are theirs (out of my overdue/due
  soon), and `assigned_to_me` («👥 Assegnati a te», with list and who assigned it) is a section
  of ERI Agenda's morning brief.
- **Notifications** — opt-in per list and per person: `PUT /v1/tasks/lists/{id}/notify`
  `{enabled}` (my preference only; `notify` on the list). When somebody adds, completes (also a
  recurring occurrence) or assigns a task through ERI, every OTHER active member who opted in
  gets a push «Lista «Casa»: Bob ha aggiunto «latte»» on their OWN devices: the route is
  `checkins.own_route(member, pref="push")` (a human of the registry, their own app
  registrations; never a group, the shared account, an agent), sent to **ERI Task's own push**
  (`app="tasks"`, §36.9.2; ERI Brain when ERI Task is not registered) and archived in the
  Notifications inbox. Never for your own actions. Deletions through ERI notify too («Bob ha
  eliminato «latte»»). Batched: at most one per list per person every `TASKS_NOTIFY_BATCH_S` (300 s): the
  first goes at once, what happens meanwhile is sent together when the window ends (worker,
  every minute). Plain edits (title, date) are not news.
- **Tools.** `task_list` `{list | shared_with: person, assigned: "me" | person}` («cosa c'è nella
  lista condivisa con Bob?»), `task_add` `{list: "Casa" | shared_with, assign_to}` («aggiungi
  latte alla lista Casa», «… e assegnalo a Bob»: without a list, the one list shared with that
  person), `task_update` `{assign_to: person | "me" | "nessuno"}`. Lines of shared lists show
  `→ Bob`, `(aggiunto da …)`, `(completato da …)`.
- **App** (ERI Task): member initials on shared lists (drawer, settings, editor), «aggiunta da /
  completata da» under the task, assignee chip «→ Bob» and picker in the editor, view
  «Assegnate a me»; Today / Upcoming / Overdue / widget leave out tasks assigned to somebody
  else; per-list «Avvisami delle modifiche degli altri»; «Crea lista condivisa» dialog (people,
  owner for admins, notify); the share screen can share with somebody not linked yet (pending).
  `/sync` also returns `user_id` (the app's «me»).
- **Worker**: `TASKS_SHARED_WORKER` (default on): the external-changes pass (§36.9.1) every
  `TASKS_EXTERNAL_POLL_S`, then batches every minute, pending shares every 5.
- **Limits**: members are known only for people of this install on the same Nextcloud.

#### 36.9.1 Changes made outside ERI (2026-10-13, branch `feat/shared-lists-external`)
Code: `assist/tasks/external.py` (+ `caldav.sync_collection / multiget / activities`); tests
`tests/test_tasks_external.py`. Somebody adds «latte» from the Nextcloud web Tasks app, ticks it
in Tasks.org (DAVx5) or deletes it in Apple Reminders: it is attributed and notified like a
change made through ERI.

- **Detect.** A pass of the shared-lists worker (`TASKS_EXTERNAL`, default on;
  `TASKS_EXTERNAL_POLL_S`, default 60, min 30) over every shared list of the install, once per
  list `key`, read from the owner's account when the owner is a person here (else a member's).
  Incremental: one PROPFIND per person (ctag of every list) says what moved; for a moved list a
  WebDAV `sync-collection` REPORT (RFC 6578) with the token stored for it returns only
  changed/deleted objects, and one `calendar-multiget` fetches those. Diffed against a snapshot
  (`task_ext_objects`: name → uid, etag, title, done) → **added / completed / changed (incl.
  reopened) / deleted**. The first pass of a list is a baseline (nothing is news); a token the
  server forgot → one full listing diffed against the snapshot. Verified on the Nextcloud AIO of
  the install (sync tokens `http://sabre.io/ns/sync/N`, multiget of the changed objects).
- **ERI vs external.** The CalDAV adapter notes every PUT/DELETE ERI makes (app, assistant,
  agents, migrations) as (resource name, resulting ETag) in `task_eri_writes` (kept 2 days); an
  object whose current (name, etag) ERI wrote is ERI's — already attributed (X-ERI-*) and
  notified (§36.9) — and is only absorbed into the snapshot. A task ERI created and another app
  changed before the next pass is compared with ERI's version (completed/changed, not «added»).
- **Attribute.** Nextcloud's Activity app, OCS `GET
  /ocs/v2.php/apps/activity/api/v2/activity/calendar_todo?since=<cursor>&sort=asc` read with the
  owner's connector (cursor per account in `task_ext_cursor`): the latest activity whose
  `subject_rich[1].todo.id` is the to-do's UID and newer than the previous pass gives the
  Nextcloud account (`user` / the `actor` parameter), mapped to a person through each person's
  own connector (same server, same username). Activity app disabled (non-200/304; looked at
  again after an hour), stream setting «To-dos» off, no matching activity, or an account that is
  nobody here → **«da un'altra app»**: never a guessed person.
- **Where it is kept: the sidecar, not the VTODO.** Writing X-ERI-* back would bump the ETag of an
  object another client has just written: every CalDAV client (DAVx5, Apple, each member's ERI
  Task) downloads it again, races the person still editing it (412s) and ERI must then recognise
  its own write — sync churn for a label. So attribution lives in `task_ext_attrib` (list key,
  uid → created/completed/changed by, or `*_ext` = another app) and the API merges it into the
  task JSON (`/sync`, list and task GETs, the assistant's tools): `created_by` (only if the VTODO
  has no X-ERI-CREATED-BY), `completed_by` (while done; ERI's own later completion/reopening clears
  it), `changed_by`, and the new booleans `created_ext`, `completed_ext`, `changed_ext`. The
  list's ctag sent to the apps gets `~eri<version>` when the attribution of that list changes, so
  a phone that already pulled the change pulls the list again to learn who did it.
- **Notify.** Added / completed / deleted (plain edits are not news) → `shared.record_event`, same
  rules as §36.9: the OTHER members who opted in to that list, own routes only, batched, never the
  actor. Unknown actor → «Lista «Casa»: «latte» aggiunto da un'altra app» to everybody opted in
  (the actor may be among them: we cannot tell). Store: `TASKS_SHARED_STORE`.
- **Limits.** Detection lag up to one pass (60 s) + the batch window. Two changes to the same
  task within one pass are seen as one (the latest activity's author). If the owner turned off
  the «To-dos» activity stream (or the activity of self-changes), those changes read as «another
  app». An ERI write and an external write landing in the same few milliseconds could be taken
  for ERI's. Lists owned by a Nextcloud account that is nobody here are read through a member.

#### 36.9.2 ERI Task's own push channel (2026-10-13)
ERI Task registers its own UnifiedPush endpoint, like ERI Chat (§26.1): `POST
/v1/app/push/register {app: "tasks"}` with the profile's own token (one instance per profile),
so shared-list notifications (`deep_link` `brain://tasks/list/<key>[/task/<uid>]` — the list key
and the UID are the same for every member) are sent with `push.send_push(..., app="tasks")` and
fall back to ERI Brain when ERI Task has no usable registration. The route stays
`checkins.own_route` (only that person's own devices). App: Settings → **Notifiche** (toggle →
POST_NOTIFICATIONS permission on Android 13+, UnifiedPush distributor, registration status, link
to the Android settings); channels **Liste condivise** (`shared_lists_v1`) and **Promemoria**
(`reminders`, also the local alarms'); the tap opens the list (and the task) in ERI Task, after a
sync if it is not on the phone yet, switching to the notification's profile; «aggiunta /
completata da un'altra app» under a task; a hint under «Avvisami» while notifications still land
in ERI Brain. Logging out removes the registration (server + distributor).

Deploy: redeploy brain-assist (new store under `/data`, nothing to migrate; §36.9.1 adds tables to
the same store and starts with a baseline pass). For a second person
(e.g. a partner who has not linked Nextcloud yet): create the household list now (they appear as
«in attesa»); when they link Nextcloud with an app password in *Impostazioni → Moduli collegati*
and open ERI Task (or within 5 minutes), the list appears for them. Each person turns on
«Avvisami» for the lists they care about.

### 36.10 Lists from the drawer and the Mealie shopping list (2026-10-13, branch `feat/eri-task-lists-shopping`)
**Lists from the drawer.** Under the lists, **+ Nuova lista** opens a dialog: name, colour (written
as the calendar colour, so Nextcloud/Apple/Tasks.org show it too) and, optionally, **Condivisa
con…** the people of the install — the same one-step household list as §36.9 (`POST
/v1/tasks/shared-lists` with `color`; somebody without Nextcloud yet is pending). Without members it
is `POST /v1/tasks/lists`; either way the new list opens. A long press on a list offers **Modifica**
(name, colour: `PATCH`) and **Elimina** (confirmation with the number of open tasks, and a warning
when it is shared). `DELETE /v1/tasks/lists/{id}` (CalDAV: `DELETE` of the collection) refuses a
list shared with the caller (403 `tasks.not_owner`, with the owner's name): on Nextcloud a sharee's
DELETE would only unsubscribe, and deleting for everybody is the owner's call — the app explains it
instead of calling. Vikunja: 501.

**🛒 Spesa.** The household shopping list lives in Mealie (§30). ERI Task shows it as a drawer
entry only when `GET /v1/tasks/shopping/status` says `available` (an ERI Chef on the server AND
the caller's own `mealie` connector). Routes (Bearer `sbmcp_*`, always the token's own user):

| Method and path | |
|---|---|
| `GET /v1/tasks/shopping/status` | `{available, reason: null\|shopping.not_linked\|shopping.unavailable}` — never calls Mealie |
| `GET /v1/tasks/shopping/lists` | `{lists: [{id, name, unchecked}], default_id, default_name}` — default = `CHEF_SHOPPING_LIST` (`Shopping` unless set), else the only/first list |
| `GET /v1/tasks/shopping?list_id=` | `{list: {id, name}\|null, items: [{id, text, quantity, unit, food, note, checked, position, label: {id, name, color, position}\|null, recipes: [{id, name, slug, url}]}], unchecked}` |
| `POST /v1/tasks/shopping/items` | `{list_id?, text}` or `{texts: [...]}`: parsed like Mealie does (its own ingredient parser: a known food of the household is linked, with unit and label; otherwise quantity + free text, and an open free-text item gets its quantity summed). No list yet: the default one is created |
| `POST /v1/tasks/shopping/check` · `/delete` · `/clear-checked` | `{list_id, ids, checked?}` / `{list_id, ids}` / `{list_id}` («svuota spuntati») |

Every write answers with the whole list. Unknown item ids are ignored (an action queued offline may
arrive after somebody else removed the item). Errors: 409 `shopping.not_linked`, 501/503
`shopping.unavailable`, 404 `shopping.not_found`, 422 `shopping.invalid`, 502
`shopping.provider_error` (Mealie's own words, e.g. the token must be linked again), 504
`shopping.timeout`.

*Who acts.* brain-assist does not talk to Mealie itself: it forwards to chef-agent's JSON routes
`/app/spesa/*` (hidden from chef-agent's OpenAPI document, so they are not tools) with exactly the
headers of an ERI Chef tool call — `X-Brain-User` and the CALLER's own `X-Connector-Token` /
`X-Connector-Url` from the connector registry (`userconn.headers_for`). A person without the
connector is refused before chef-agent is called, never served with somebody else's token. Which
chef-agent: the operator's `MCP_USER_CONNECTORS` rule for `mealie` (the server the deployment
already trusts with Mealie tokens); its `CHEF_API_KEY` is the one stored (encrypted) on the
registered tool server at that URL. chef-agent keeps its own rules (`MEALIE_URL` /
`MEALIE_ALLOWED_URLS`, one Mealie client per request). A list shared by a Mealie household is
shared by design: everybody in it sees the same list, each with their own token.

*App.* Grouped as Mealie shows it: to buy by label (the list's `labelSettings` order), unlabelled
items under «Altro», then «Nel carrello»; tap = spunta, ✕ = delete, top bar = «Svuota spuntati»
and the list picker when the household has several lists; pull to refresh; «dalla ricetta X»
under an item opens the recipe in Mealie. Offline first: the last copy and a queue of actions
(add/check/delete/clear) live in the profile's task database (`meta` key `shopping.state`);
actions apply at once and are sent in order when the server answers (a network or server error
keeps the queue, a 4xx drops that one action; an item added offline and then checked or deleted
is pointed at the id the server gave it). The «Oggi» widget shows «🛒 N» (items left to buy)
from that copy.

Deploy: chef-agent and brain-assist (no new settings: `MCP_USER_CONNECTORS=mealie=…` is already
there for ERI Chef); then the ERI Task APK.

### 36.11 One task store per person everywhere; Vikunja as an optional integration (2026-10-13, branch `cleanup/vikunja-out`)
Until this change mem0-api, mem0-mcp and the dashboard still read ONE Vikunja account, the
owner's (`VIKUNJA_TOKEN` on mem0-api): tasks existed for one person outside ERI. Now every
consumer reads the CALLER's own store through brain-assist (`tasks.resolve`, §36.1):

| Consumer | Now |
|---|---|
| `/v1/ask` task layer, `/v1/today` task section (dashboard Oggi, phone Today, the widget), `/v1/stats` KPI, `/v1/timeline` completed tasks | mem0-api → `GET /v1/internal/tasks?user_id=` (the request's user, after `norm_user`; only if the actor may WRITE that user — a `reader` grant does not open somebody's to-do list) |
| mem0-api `/v1/tasks/*` (dashboard Task tab + Oggi quick-add, MCP tools) | per-user proxy: `GET /v1/tasks/lists`, `GET /v1/tasks/?done=false\|true\|all&list_id=`, `POST /v1/tasks/`, `PATCH /v1/tasks/{ref}`, `DELETE /v1/tasks/{ref}`, all with `user_id` (empty = the caller; `require_writable_user`). Errors keep brain-assist's code in `X-Error-Code` (`tasks.not_configured` 503…) |
| mem0-mcp `list_task_projects`, `list_tasks`, `create_task`, `update_task` | same names, the caller's own store (`_task_user`: a service token may name anybody, a person only themselves). Ids are refs (`[abc123]`), lists are ids from `list_task_projects`, priority 0–3, `due` a day or ISO with offset |
| health probe (`/v1/health/services`) | `brain-assist` (its `/health`) instead of `vikunja` |

`/v1/today`'s task section keeps its shape (`overdue`, `due_soon`, `open_count`, `top`; rows
`{id, title, project_id, due_date, priority}`, now `id` = ref, `project_id` = list id, `list` =
its name) plus `configured` (false = no store linked: the dashboard invites to link one). Open
tasks of a shared list assigned to somebody else are theirs, not counted (as in the brief).

**`/v1/internal/tasks/*`** (brain-assist, `tasks/internal_api.py`): the internal service token
(`INTERNAL_TOKEN`, the one the host cron uses for `/v1/internal/jobs/*`) — container to container,
never reachable through the dashboard's nginx. `GET /lists?user_id=` → `{configured, backend,
lists, default_list_id}`; `GET ?user_id=&done=&list_id=` → `{configured, backend, tasks: [{id
(ref), title, notes, done, due, priority, list_id, list, labels, completed_at, assigned_to,
mine}]}`; `POST ?user_id=` `{title, list_id?, notes?, due?, priority?, labels?}`; `PATCH
/{ref}?user_id=` (fields; `due: null` clears; `list_id` moves); `DELETE /{ref}?user_id=`. Not
linked = `configured: false` on reads, 503 `tasks.not_configured` on writes. mem0-api holds the
same value as `ASSIST_INTERNAL_TOKEN` (or `ASSIST_INTERNAL_TOKEN_FILE`) and calls `ASSIST_URL`
(default `http://brain-assist:8000`); without it tasks are «not countable» (`tasks: null` in
`/v1/stats`, an empty unconfigured section in `/v1/today`), never somebody else's.

**Vikunja is an optional integration, not a component.** A fresh install uses the native store
(CalDAV VTODO on each person's Nextcloud). A person who already uses Vikunja links THEIR OWN
instance in *Profili → Moduli collegati → Attività (ERI Task)*: `Archivio = vikunja`, `URL
Vikunja`, `Token API Vikunja` (per-person connector `tasks`, §36.1); ERI, ERI Task, the
dashboard, `/v1/today` and the MCP tools then use it like any other store (no sharing: 501
`tasks.unsupported`). No container, env var or install-wide account is involved; the stack no
longer ships or expects a `vikunja` service. `assist/tasks/migrate.py` (§36.7) stays for whoever
moves from Vikunja to CalDAV.

### 36.12 Task stores register themselves (2026-12-17, branch `feat/task-backend-registry`)
A store is **two files at most, both additive**: an adapter in `brain-assist/assist/tasks/` and,
only if it needs credentials the existing `tasks` connector does not have, a connector in
`packages/brain_core/connectors/<slug>.py` (the Settings form, encrypted storage and masking come
from the connector registry; brain-assist does not import it). `resolve.py`, `features.py`,
`routes.py` and `shared.py` are not edited.

- The adapter ends with a module-level `STORE = StoreSpec(slug, label, build, default=False)`
  (`assist/tasks/registry.py`). `build(ctx)` gets `ctx.cfg` (the person's `tasks` connector),
  `await ctx.conf("<service>")` (any other of their connectors), `ctx.tz`, `ctx.user_id`, and
  returns the adapter, or `None` when the person has not linked it (`reason: not_linked`).
- Discovery is lazy (first use). Modules of the package that are not adapters are in a frozen
  `registry._SKIP`; a guard test fails when a module is neither listed nor declares a `STORE`.
  A duplicate slug, a second default or a module that fails to import raises at first use, naming
  the module.
- **The slug is public API**: stored in `tasks.backend` and returned as `backend` by
  `/v1/tasks/status` and the sync response. `caldav` and `vikunja` never change.
- Exactly one store is `default=True` (`caldav`). It serves an empty `backend` and an **unknown**
  one (logged as a warning). A KNOWN slug whose builder returns `None` is `not_linked`, never a
  fallback: vikunja without a token does not silently show the CalDAV store.
- What an adapter can do is read from its `Capabilities`, not from its name: shared lists
  (`/v1/tasks/lists/{id}/shares`, pending shares, members) require `Capabilities.sharing`, and
  then the adapter's `origin` / `user` attributes (read with `getattr`: a sharing store without
  them degrades to "no principal", it does not crash). Error codes are the contract of
  `backend.py` (`tasks.not_found` 404, `tasks.conflict` 412 with `current`, `tasks.unsupported`
  501, `tasks.invalid` 422, …) and are the same for every store.
- The `backend` connector field stays free text (no dropdown yet): a store with its own connector
  is selected by typing its slug; `vikunja_url` / `vikunja_token` stay in the `tasks` connector
  (no migration of stored data).
- Tests: `tests/test_tasks_registry.py` (discovery, guard, a dummy store found without touching
  core files) and `tests/test_tasks_contract.py` (one `/v1/tasks/*` suite run against every store).
- Out of scope: notes backends (a stateful per-person choice, not a builder), CONTRIBUTING.md.
