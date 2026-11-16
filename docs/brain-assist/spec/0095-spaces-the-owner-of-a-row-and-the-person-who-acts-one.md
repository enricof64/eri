## 95. Spaces: the owner of a row and the person who acts; one project list (2026-10-25, branch `fix/spaces-30-35b`)

Tickets #30 and #35 (part 2). In a work space a chat, a session or a project folder is **owned** by the
space's work scope (§53.2, §54): that is where it lives, who sees it and which permissions apply. The
**actor** is the person who writes or starts it (`spaces.person(p)`). Several checks used the owner where
they had to use the actor; this section fixes them. Personal rows and requests are unchanged (the golden
files of §53.4, §54.9 and §55.8 still pass).

### 95.1 ERI Code sessions in a work space

- brain-assist sends `actor` (the person) next to `owner` (the work scope) in `POST /sessions` to
  code-runner, for work sessions only.
- code-runner's full-access guard (§83.3) checks `actor or owner` against `CODE_FULL_ACCESS_OWNER`: a
  session in a work space started by the server owner is created, with full access; one started by any
  other member is refused with `403 runner.full_access_owner`. The full-access credentials are never
  handed to another member. The session stores `actor` (in its JSON only when set).
- brain-assist passes a runner `403` through as `403` (it used to become a generic `502`).
  `POST /v1/code/sessions` answers `403 code.full_access_owner` with the runner's reason, and so does
  «Prepara un piano» / «Fai lavorare ERI» on a ticket (§85), which opens its session through the same route.
- The plan made from a ticket (#35) therefore runs as the person, on the ticket's project; when it cannot
  start, the client receives the real reason.

### 95.2 Folders of a work chat or project

- The folder sources of a row owned by the work scope are **the actor's**
  (`project_folders.source_owner(owner, person, space_scope)`):
  - Nextcloud: the person's own account;
  - server folders (`local`, §21.10): only when the person is in `PROJECT_FOLDER_LOCAL_USERS`. Any other
    member of the space never sees them, never picks them and never reads them.
- This applies to the folder picker (`GET /v1/history/folders`), the project and conversation files,
  preview, raw, reindex and «save to project» routes, saving `knowledge_folders` (`check_providers`) and
  the turn (`for_turn`).
- A folder stays bound to the chat or the project. Its index is keyed by the row's owner (the work scope),
  never by the person's personal memory.

### 95.3 A chat in a work space started by a turn

- A project-scoped member who reaches **exactly one** project whose chat folder exists chats in it
  (visibility `project`) instead of getting `403 space.project_required`.
- Every other case is unchanged: the clients create project chats first (§56.3, §78), so a chat opened from
  a project carries its `project_id`; a turn without one gives a private chat flagged `needs_project`.

### 95.4 One project list (`assist/code/project_catalog.py`)

The ERI Code owner only (`require_owner`), from the personal space (`409 code.personal_only` with a work
space header). Projects are read and written in mem0-api **as the person** (new internal routes:
`GET /v1/internal/spaces?as_user=`, `POST /v1/internal/spaces/{id}/projects?as_user=`), so membership and
capabilities decide there.

| Route | |
|---|---|
| `GET /v1/code/catalog/all` | `{projects, unlinked, spaces}`: every project of every space of the person that has a primary repo or a `code_path`, each with `space {id, name, kind}`, `primary`, `code_paths` and its local `folders` (`path, branch, dirty, forks, last_commit`); the folders of no project in `unlinked` (with their first `remote`) |
| `POST /v1/code/projects/from-repo` | `{space_id, url, name?, code_path?}`: the repo as seen with the space's connections (the inventory of §52) becomes a project: primary link, its mirrors (`mirror_of`), `journal_slug`, optionally a `code_path`. `404 code.repo_not_found`, `409 code.repo_attached`, `422 code.folder_invalid` |
| `GET /v1/code/projects/{id}/folders?space_id=` | the local folders (clones and worktrees included) whose remote is the project's primary, or already a `code_path`; read only |
| `POST /v1/code/projects/{id}/folders` | `{space_id, path}`: links a top-level folder of the projects root as `code_path`. The name matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$` and must be in the runner's listing (`422 code.folder_invalid`); `same_remote` says whether its remote is the primary |
| `GET /v1/code/connections/usage` | for each saved connection of the person, the work spaces that link it (`linked`, `spaces`) |

- A local folder is not a project. Forks and worktrees stay inside their project (§86); they are never
  separate rows.
- code-runner's `/projects?details=true` adds `last_commit {sha, subject, date}` to git rows.

### 95.5 Clients

- **ERI Chat (Android)**: «Recenti» no longer has the Personale/Lavoro chips; it shows every space. The new
  ERI Code session picker in the personal space reads `/v1/code/catalog/all`. It lists the work projects
  («name · space»); tapping one opens Code in that project's space (§78 jump). Below them come the
  «Cartelle non collegate» and the folders of personal-space projects. An older server leaves the picker
  as before.
- **Dashboard**: Sistema → Spazi shows «Spazio: <name>» on a work space, and «Sposta in…» says «Da A a B».
  The GitHub App card reads «GitHub App non configurata (facoltativa…). Il collegamento con token funziona
  già.», with «Configura». Connections with the same provider and name are flagged: each shows its dates and
  the spaces using it, and the unused one can be removed. A work space's projects section offers «Aggiungi
  progetto da repo» and, per project, «Collega cartella locale».

### 95.6 Not in this change

- A member who is not the server owner cannot start an ERI Code session on a full-access runner: the
  runner is full access for every session, so it refuses with the reason. Sessions without full access
  for members need a second runner, or full access per session (an owner decision).
- Auto-linking a new chat on the server for a person who reaches the whole space would need the number of
  the space's projects in the space context; the clients do it instead (§95.8).

### 95.7 No space selector: one project list, the space is where a project lives (#30, part 3)

Owner decision: one project list everywhere, no Personale/Lavoro selector in any client. The separation of
spaces stays on the server (memberships, permissions, sharing, §50–§54); a person's clients reach a work
space by opening one of its projects.

- **Dashboard.** The segmented switch (sidebar) and the mobile space pill are gone (`#space-switch`,
  `#mh-space` stay in the markup, always hidden). With at least one work space:
  - the personal sidebar starts with **Progetti** (`navGroups(work, hasWork)`, group `progetti`); on the
    phone Progetti takes Cerca's place in the bottom bar, Cerca moves to «Altro»;
  - Progetti lists the projects of **every** work space of the person (`mergeProjects`), with the space
    only as a small label when there is more than one; the open-ticket counts come from each space;
  - opening a project of a space that is not active enters that space silently (`switchTo(id, {quiet})`)
    and shows the project page; inside, the Lavoro shell is the one of §56.2 (Oggi Lavoro, Progetti,
    Ticket, Chat, Altro and the space's sections) plus **«Tutte le sezioni»**, which leaves the space and
    lands on Oggi;
  - the space's name stays visible as context (the LAVORO pill of the top bar, the sheet's header);
  - `?space=<id>` deep links (work notifications, §54.6) work as before; the stored `sb-space` reopens
    the last space entered.
  - Sistema → Spazi (members, permissions, connections) is unchanged: it is where a space is managed.
- **ERI Chat (Android).** No switcher anywhere (§78, and the «Tutti gli spazi» chips of «Recenti» went in
  §95.5). Code's picker is the one project list (§95.4).

### 95.8 A new chat and its project

- A chat opened **from a project** is created in that project: the dashboard's project page «Nuova chat»
  passes the project (`openLater({newChat, brainProject})`), and the chat starts in its chat folder
  (created on first use, shared with the project).
- «+ Nuova chat» **inside a work space** asks **«A quale progetto?»** (dashboard modal, ERI Chat
  `NewWorkChatDialog`). The first choice is **«Nessun progetto — chat normale»**, selected by default;
  the open chat's project is selected instead when the new chat starts from inside it. The question is
  asked even with one project (§95.10). «Nessun progetto» gives a normal chat (dashboard: in the space,
  flagged `needs_project`; ERI Chat: a personal chat). The «Chat privata» switch shows only once a
  project is chosen, and its subtitle states the current setting («Attiva: la vedi solo tu» /
  «Disattivata: tutti nel progetto possono leggerla e continuarla»).
- In the personal space «+ Nuova chat» is a normal chat, as before.
- Through its project a chat reaches the project's `code_path` folders, repositories, code graph, tickets
  and ERI Code sessions (§61–§63, §95.2). Branches, forks and worktrees are shown **inside** the project
  (Codice: branches, «Fork» and the fork graph of §86–§87; Code's picker folds forks under their project):
  never one project per branch.

### 95.9 «Prepara un piano» end to end

`tests/test_ticket_plan_e2e.py` follows a ticket from «Prepara un piano» to the plan in the ticket: the
session is opened in Plan mode with `owner` = the work scope and `actor` = the person; every ticket read and
write is as the person (`via eri:code`); the ticket is assigned to ERI and keeps its status; the proposed
plan is posted once as ERI's comment; a runner refusal reaches the client as `403 code.full_access_owner`
with its reason, with no session linked and no comment written; a ticket ERI cannot work on answers with
its `reason`.

### 95.10 One person, no space names (#30, after v1.0.5)

Owner decision: in a single-person install the clients show **no space at all**. Space names are shown
only when the person's projects live in **two or more work spaces** (ERI Chat
`ChatSpaces.labelsShown`, dashboard `spaceLabelsShown`). Otherwise:

- no space line in «A quale progetto?» or in the chat header (ERI Chat's «• Lavoro» subtitle);
- «Recenti» chips show the **project** name only («Acme Care», not «Lavoro · Acme Care»);
- Progetti is one flat list (no Personale/Lavoro group headers);
- the dashboard composer's placeholder names only the project.

ERI Code: `GET /v1/code/sessions` no longer lists a session whose conversation is in the trash or purged
(§74); restoring the chat brings the session back. Before, the Code page offered such a session and
opening it answered 404 («Non trovato sul server»).

