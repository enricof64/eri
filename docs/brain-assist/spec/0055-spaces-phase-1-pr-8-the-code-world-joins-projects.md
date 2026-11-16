## 55. Spaces, Phase 1 PR 8: the code world joins projects (2026-10-15, branch `feat/spaces-p1-code`)

[Design](../../design/spaces-and-work.md) §2.4, §3.1 (ERI Code row), §9.1 PR 8; owner decisions 4, 8 and 9.
Modules: `assist/code/work.py` (new), `assist/code/service.py`, `assist/code/routes.py`,
`assist/code/forges.py`, `assist/code/memory.py`, `assist/spaces.py`, `assist/skills/`. In mem0-api: the
member's `code` flag and `code`/`code_project_ids` in the space context. In code-runner: a work session
never gets the host tools by default (since §143 only on request, for an owner/admin of the space who is the
server's owner) and reads one code graph.

In the personal space ERI Code is the owner's, exactly as before (§25, §28). This PR opens it in a work
space, by space role, on the projects' primary repositories.

### 55.1 Who may use ERI Code in a work space

| Membership | ERI Code |
|---|---|
| owner, admin | yes, by role |
| member | only with the `code` flag (`POST/PATCH /v1/spaces/{id}/members {code: true}`, owner/admin; stored in `limits.code`, audited) |
| project-scoped member | in the projects of their scope where the rule above holds (`code_project_ids`) |
| non-member | `404 space.not_found` (as every space URL) |

- `require_code(p)` replaces `require_owner(p)` on every session route. In the personal space it **is**
  `require_owner` (`CODE_OWNERS`, the owner's own clients). In a work space it reads the space context
  (`SpaceContext.code`, `code_project_ids`): `403 code.space_forbidden` without the permission.
- The client must be **the person's own**: `CODE_TOKEN_NAMES` when set, else `app-<person>`,
  `app-<person>-*`, `eri-chat-<person>*`, `web:<person>` (`403 code.client_forbidden`).
- An older mem0-api without `code` in the context: no ERI Code in work spaces (fail-closed).
- Stays personal: `GET /v1/code/maintenance`, `POST /v1/code/maintenance/gc` (`409 code.personal_only`),
  the forge connection writes (§54.7: from the personal profile), the repo inventory (§52).

### 55.2 Only the project's primary repository (owner decision 8)

A project's codebase (`work.describe`):

- its **primary** repo link (`role: primary`; a single repo link not yet classified by the inventory
  counts as primary; a `mirror` never does);
- its `code_path` links (folders under `CODE_ROOT`).

A local folder belongs to a project when a `code_path` names it, or when one of its remotes **is** the
primary (`repo_key`, as §52: https / ssh / `.git` / credentials do not matter). A folder whose only
remote is the mirror is not the project's: the session clones the primary instead.

| Route in a work space | Answer |
|---|---|
| `GET /v1/code/catalog` | `projects`: the folders of the person's code projects, each with `project_id`, `project {id, name, slug, primary}`, push targets; `space_projects`: every code project (`local`, `clone`); `connections`: the space's |
| `GET /v1/code/projects` | the same folders |
| `GET /v1/code/connections`, `/capabilities` | the space's connections (`can_manage: false`; managed from the personal profile); finish actions `keep`, `discard`, `pr` |
| `POST /v1/code/sessions` | `mode: worktree` on a folder of a project, or `mode: clone` of the **primary** through a connection **of the space** with `project_id`. `project_id` is optional for worktree (found from the folder). `direct` (the folder itself, phone approval + snapshot): the space's owners/admins only; `new`, or `direct` by anyone else: `422 code.mode_work` |

Errors: `422 code.project_required` (the folder holds no project's primary), `422 code.not_primary`,
`404 code.project_not_found`, `404 code.connection_not_found`, `422 code.work_only` (`project_id` or
`visibility` in the personal space).

**Push targets** are the remotes that are the primary, through the space's connections; a mirror is
never one (`422 code.no_target`). A linked connection (§54.7) reads its person's token **at use time**,
for the clone and for the approved push: no token is ever copied or stored with the session.

### 55.3 The session row and who sees it

`code_sessions` gains, added on open (all nullable; personal rows unchanged):

| Column | |
|---|---|
| `author` | the person who started it |
| `visibility` | `project` (default) or `private` |
| `driver` | who drove the latest run (message, resume, plan review) |
| `project_slug` | the brain project's slug (its coding journal) |

`owner` stays the work scope (§54); `space_id` and `project_id` are set.

- **Who sees, continues and acts** (the chat rule of §54.2, owner decision 9): a `project` session —
  every member with ERI Code in its project; a `private` one — its author only. Everybody else: `404`.
- **Who rearranges** (`DELETE`, `PATCH /v1/code/sessions/{id} {visibility}`): its author or an
  owner/admin (`403 code.manage_forbidden`). Its conversation follows the visibility.
- **The conversation** is a work chat of the project's folder (§54.3), created with the project's
  name when the project has none yet: `space_id`, `author`, `visibility`.
- **The JSON** of a work session adds `space_id`, `project_id`, `ticket_id`, `author`, `visibility`
  and, in lists and details, `can_manage`. A personal session's JSON is unchanged.

### 55.4 What the session reads and where its work goes

- **To code-runner**: `owner` = the work scope; `meta.space_id` and `meta.project_id`. code-runner then
  never offers the host tools (§27) to the session from the start, whatever `CODE_HOST_PROJECTS` says (since
  §143 they can be turned on by request, §27.9, by an owner/admin of the space who is the server's owner), and its
  `graph_*` tools read only the graph of the session's own repository.
- **Skills**: the person's skills of scope `work`/`everywhere` (§53).
- **Models and paid spend**: the person's (`model_registry.visible`, `resolve_code`, `paid_models`).
  `GET /v1/models/registry` answers for the person in every space (unchanged in the personal one).
- **Project context** (§25.14): earlier sessions of the space that the person sees, the coding journal
  of the **space scope** for the project's slug, the code graph of the primary. Not the legacy project
  doc and not the agentmemory lessons: they are the owner's personal sources.
- **Coding journal** on close: `user_id` = the work scope, `project` = the brain project's slug. A
  private session writes no entry (the whole space reads the journal).

### 55.5 Approvals and pushes go to the person

- A tool approval asked by the agent goes to the **driver**, with the space (`requested_by`, §54.5);
  only they can decide it.
- The end-of-run push goes to the driver, with `space` (never the work scope, never WhatsApp).
- The draft PR asked by a member goes to that member's phone; the push uses the space's connection.

### 55.6 Members who leave

Work that runs later checks the membership again (`service.acting`, `spaces.recheck`, as §54.5):

- when a watcher starts following a run (also after a restart);
- when the agent asks for an approval;
- at the end of a run.

A driver who left (`space.member_gone`) or lost ERI Code in the project (`code.permission_gone`):

- the pending approval is denied, the others cancelled;
- the run is aborted, and a queued follow-up does not start;
- no push;
- the conversation says so (`member_gone`, it/en/fr);
- the session stays the project's: another member can resume it and becomes its driver.

With the flag turned off, the watchers of work sessions stop (their rows rest).

### 55.7 mem0-api

- `MemberBody.code`, `MemberPatch.code` (bool): stored as `brain_space_members.limits.code`, audited in
  `member.add` / `member.update` (`code: true|false`). `member_view` (full) adds `code`, true for owners
  and admins.
- `GET /v1/internal/spaces/{id}/context` adds `code` and `code_project_ids` (additive; from the
  membership row, `sp.can(…, C_CODE, code_permission=limits.code)`; fail-closed without it).

### 55.8 Personal: zero change

- `tests/golden_personal_code.json` was produced **on main** by `tests/spaces_code_golden.py`. It holds
  what the Code owner reads (catalog, projects, connections, capabilities, models, sessions, one
  session, the approvals, the conversation) and causes (every request to code-runner with the forge
  token masked, every push, the stored rows) through a session's life: create, create empty, first
  message, a tool approval, end of run, draft PR approved and executed, keep.
- This branch produces the same JSON with the flag off and on.
- The new columns are added on open (no migration step); an older image ignores them.

