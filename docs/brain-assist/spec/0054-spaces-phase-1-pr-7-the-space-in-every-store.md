## 54. Spaces, Phase 1 PR 7: the space in every store (2026-10-15, branch `feat/spaces-p1-stores`)

[Design](../../design/spaces-and-work.md) §2.5, §2.7, §3.1–§3.2, §7.3, §7.5, §9.1 PR 7; owner decisions 3,
4 and 9. Modules: `assist/spaces.py`, `assist/history/`, `assist/bgtasks.py`, `assist/followups.py`,
`assist/schedules/`, `assist/approvals.py`, `assist/autoresume.py`, `assist/agents/`,
`assist/mcp_client/`, `assist/artifacts/`, `assist/inbox.py`, `assist/notify.py`, `assist/turns.py`,
`assist/code/`. In mem0-api: `project_ids` in the space context, `POST /v1/internal/spaces/{id}/audit`.

PR 6 ran a work turn AS the work scope. This PR writes the space explicitly in every store, binds chats
to projects, and re-opens what PR 6 kept closed in a work space: background tasks, Deep Search,
follow-ups, their pushes, and project-scoped members.

### 54.1 Columns

All nullable. `NULL` = the personal space of the row's owner, exactly as before: no row is rewritten,
and an older image keeps working on the new schema.

| Store | Table | New columns | How it migrates |
|---|---|---|---|
| `history.sqlite` | `projects` | `space_id`, `brain_project_id` | migration 10 |
| | `conversations` | `space_id`, `author`, `visibility` (`private` \| `project`) | migration 10 |
| `agents.sqlite` | `agents` | `space_id`, `created_by` | migration 4 |
| `mcp.sqlite` | `mcp_servers` | `space_id` | added on open |
| `schedules.sqlite` | `schedules` | `space_id`, `project_id`, `trigger` (`cron`), `run_as` | added on open |
| `ops_approvals.sqlite` | `approvals` | `space_id`, `requested_by` | added on open |
| `bg_tasks.sqlite` | `bg_tasks` | `space_id`, `requested_by` | added on open |
| `artifacts.sqlite` | `artifacts` | `space_id` | added on open |
| `notifications.sqlite` | `notifications` | `space_id` | added on open |
| `followups.sqlite` | `followups` | `space_id` | added on open |
| `code_sessions.sqlite` | `code_sessions` | `space_id`, `project_id`, `ticket_id` | added on open |
| | `code_connections` | `space_id`, `linked_from`, `linked_by` | added on open |

In a work space the `owner` of a row stays the **work scope** (PR 6). The person is in `author`,
`created_by`, `run_as` or `requested_by`.

Every list endpoint filters by the active space:

- in the personal space it adds `space_id IS NULL`;
- in a work space it shows that space's rows only.

A row is never visible in another space, and another person gets `404`. The JSON of a personal row
is unchanged. A work row adds `space_id` and its own fields.

### 54.2 Chats in a work space (owner decisions 3 and 9)

| | Who sees it | Who continues it (turns, regenerate, branch, own approvals) | Who renames, refiles, changes visibility, deletes |
|---|---|---|---|
| `project` (default for a chat created in a project) | every member of the project | the same | its `author`, or an owner/admin of the space |
| `private` | its `author` only | its author | its author, or an owner/admin |

- **Creating a project chat:** `POST /v1/history/conversations {project_id, visibility?}` in the work
  space. The `author` is the person, and `visibility` defaults to `project`.
- **A chat started by a turn has no project.** It is `private`, and the lists flag it with
  `needs_project: true`. The clients create project chats first.
- **The daily conversation** (side-key Assist) of a work space is per person: its key is suffixed
  with the person.
- **Pin and archive** are per member (`conversation_user_state`, keyed by the person).
- **What a work row adds** to the lists and the conversation:
  - `space_id`, `author`, `visibility`, `needs_project`, `can_manage`;
  - `project: {id, name, brain_project_id}`, the label of «Recenti».
- **Refused in a work space:**
  - `PUT /v1/history/settings` (retention), except for an owner/admin;
  - `POST /v1/history/import` → `409 history.import_personal_only` (moving chats is PR 10);
  - `visibility` on a personal chat → `422 history.visibility_work_only`.

### 54.3 Chat folders are the projects' chat folders

- **In a work space,** `POST /v1/history/projects` requires `brain_project_id`. Without it the
  answer is `422 history.project_required`.
  - The project must be one of the space's projects that the person can reach. brain-assist asks
    mem0-api as the person; otherwise `404 history.project_not_found`.
  - A project has at most one chat folder per owner: `409 history.project_exists`.
  - The folder carries `space_id` and `brain_project_id`.
- **In the personal space,** `PATCH /v1/history/projects/{id} {brain_project_id}` links a personal
  folder to a project of the personal space, and `""` unlinks it (design M4; with the flag on only).
  A work folder stays its project's: `409 history.project_link_fixed`.

### 54.4 Project-scoped members

PR 6 refused them with `403 space.project_scoped`. Now they chat **inside their projects**:

- **What they see:** only the folders and chats of their projects. A chat started outside a project,
  or moved out of one, is refused with `403 space.project_required`.
- **Tools they cannot run:** the space-wide memory, which is not filtered by project
  (`spaces.SELECTED_DENIED`: `ask_brain`, `remember`, `journal_note`), and the space's MCP/OpenAPI
  tools. No prefetch and no agents either. Project-filtered reads in turns come later.
- **End-of-conversation memory:** none for their chats, and none for any **private** work chat. A
  private chat stays its author's.

### 54.5 Work that runs later

- **Stored principals.** `spaces.dump(p)` stores `space_id` and the person (`speaker`) next to the
  principal. `spaces.stub` reads it back as a placeholder, which is fail-closed: the space profile
  applies and it has no project.
  - `auth.current_scope` calls `spaces.recheck`: it asks mem0-api again, bypassing the cache.
  - A person who left gets `403 space.member_gone` and the work stops.
- **`SPACE_TOOLS` adds** `delegate_task`, `background_task_status`, `deep_research`,
  `research_status`, `follow_up`. The «Deep Search» toggle follows the same profile.
- **Background tasks and Deep Search:**
  - `user_id` is the work scope; `requested_by` and `space_id` are set.
  - The bg loop offers only the space's tools.
  - Lists and status show only the person's own tasks of that space.
- **Follow-ups:** `space_id`. The run is rebuilt in the space and writes in the conversation as the
  work scope. A person who left ends it (`member_gone`).
- **Schedules:**
  - `owner` is the work scope, `run_as` the person; `project_id` is optional and validated in the
    space.
  - A project-scoped member must name one of their projects.
  - Visibility: members read the space's tasks; a project-scoped member reads those of their
    projects.
  - Changes (`PATCH`, `DELETE`, run): the creator, or an owner/admin.
  - Results go to the project's chat folder (`project`), or to the schedules folder (`private`).
- **Approvals:**
  - Each request stores `space_id` and `requested_by`.
  - Only the person who asked sees and decides it. They can do it from the space, or from their
    personal profile — the phone that got the push. There `GET /v1/app/approvals?all_spaces=true`
    lists them.
  - Approving re-checks the membership.
  - The MCP executor runs as the space, with the broker claims `spc`/`srl`.
  - The automatic continuation (§26.5) runs as the person in the space.
  - Another member sees the card in a shared chat with `can_approve: false`.
- **Agents:**
  - `space_id` and `created_by` are set.
  - Visibility `everyone` of a work agent = the members of that space, never the install's gallery.
  - Personal agents are never listed in a space.
  - Edit and delete: the creator, or an owner/admin.
- **MCP/OpenAPI servers:**
  - `space_id` is set.
  - Managed by an owner/admin of the space who is also in `MCP_OWNERS`; members use them.
  - The slug stays unique install-wide: it names the tools.
- **Tool credentials:** in a work space `caller.acting_user` is the work scope, so tool servers get
  the **space's** connectors, never the person's.
- **Artifacts:** `space_id`. Visibility is that of their chat.
- **Code sessions:** `space_id`, `project_id`, `ticket_id`, filtered by space. ERI Code itself
  stays personal until PR 8.

### 54.6 Notifications

- **`notify(..., space={id, name})`:**
  - archives `space_id`;
  - adds `space` to the push and `?space=<id>` to a `brain://` deep link;
  - never goes to WhatsApp, as a channel or as a fallback.
- **Who gets the push:** what a work principal causes (detached turn, bg task, follow-up, schedule,
  approval and its outcome) is pushed to the **person**, with the space.
- **Inbox:** `GET /v1/app/notifications`, `/unread-count` and `/read-all` show the personal space's
  notifications, or the active work space's. `?all_spaces=true` shows every space of the person.

### 54.7 Forge connections in a work space (owner decision 4)

| Method and path | Who | What |
|---|---|---|
| `GET /v1/code/connections?space_id=` | member | the space's connections (`can_manage` for owner/admin) |
| `POST /v1/code/connections/{id}/spaces {space_id}` | the connection's owner, owner/admin of the space, from the dashboard | **links** a saved connection: a space row with `linked_from`, no token (`token_enc` empty); the token is read from the person's row at use time |
| `DELETE /v1/code/connections/{id}/spaces/{space_id}` | who linked it, or an owner/admin | removes the link |

- **Deleting** the saved connection removes its links.
- **Audit:** link and unlink are written to the space's audit (`connection.link` /
  `connection.unlink`, names only).
- **The repo inventory (§52)** of a work space uses the space's connections only.
- **Errors:**
  - `409 code.connection_linked` and `409 code.connection_from_personal` (call from the personal
    profile);
  - `409 code.connection_link_broken` when the source is gone;
  - `403 code.connection_space_role`.

### 54.8 mem0-api

- `GET /v1/internal/spaces/{id}/context` adds `project_ids` (additive).
- `POST /v1/internal/spaces/{id}/audit?as_user=` `{action, target, detail}`:
  - service credential only;
  - `action` is `connection.link` or `connection.unlink`;
  - the person must be a member; otherwise `404`. With the flag off: `404`;
  - `detail` is clipped to names.

### 54.9 Personal: zero change

- `tests/golden_personal_stores.json` was produced **on main** by `tests/spaces_stores_golden.py`.
  It holds every list a person reads from the stores above: history (lists, folders, categories,
  one conversation, export), agents, MCP servers, schedules, background tasks, notifications,
  approvals, artifacts, follow-ups, code connections and sessions.
- This branch produces the same JSON with the flag off and on.
- The migrations were rehearsed on copies of a production install's stores:
  - the personal listings are identical before and after;
  - the old image reads the migrated stores unchanged;
  - re-opening is a no-op;
  - row counts are unchanged.

