## 56. Spaces, Phase 1 PR 9: the space switcher in the apps (2026-10-15, branch `feat/spaces-p1-switcher`)

[Design](../../design/spaces-and-work.md) §7.1, §7.3, §3.3–§3.5, §9.1 PR 9; owner decisions 1–7 and 9. The
clients learn the spaces of §46–§55. Web dashboard and backend in this PR (9a); the Android apps in its
companion (9b), on the contract below.

**With `SPACES_ENABLED` off — the production default — nothing changes for anybody**: `GET /v1/spaces`
answers `enabled: false`, the clients show no switcher, send no `X-Brain-Space`, and Sistema has no
«Spazi» section. With the flag on, a person with a single space (Personal) also sees nothing new.

### 56.1 The switcher (every client)

- **Shown** only when `GET /v1/spaces` says `enabled: true` **and** lists more than one space.
- **Chosen per device** (dashboard: `localStorage` `sb-space`; apps: per device and per profile). A
  stored space that is no longer listed falls back to Personal, silently.
- **Sent** as `X-Brain-Space: <ws_…>` on REST and `hello.space_id` on the WebSocket, only while a work
  space is active. Personal is never sent (no header = Personal, §50.1).
- **Deep links** `?space=<id>` (the push of a work notification, §54.6) switch with a toast («Passato a
  Lavoro»). A space the person does not have is refused with a toast; the client stays where it was.
- **Signal**: the active work space tints the shell with its colour (`#rrggbb` from the server, anything
  else ignored) and its name is shown in the top bar; the chat composer reads «Lavoro · Acme Care · Scrivi
  a ERI».
- ERI Task and ERI Note stay personal (§7.1): no switcher there.

### 56.2 The dashboard in a work space

- **Header**: `api()` (mem0-api), `assist()` (brain-assist), the answer stream of Cerca, the search
  palette, the dock, the voice chat and the ERI Code event stream add `X-Brain-Space`; the chat's
  WebSocket puts the space in `hello` (a browser cannot set headers there) and is reopened when the space
  changes.
- **Sections**: only the space-aware ones stay in the menu — Chat, Cerca, Memorie, Documenti, Diario,
  Sessioni — plus Sistema. The others read personal data (agenda, mail, home, health, places…) and are
  hidden instead of answering 403; opening one lands on Chat.
- **Sistema stays personal**: its calls go without the header (the server administrator is an
  administrator only outside work spaces, §50.2). The dock and the voice chat follow the active space
  whatever section is open.
- **The active archive** is the space's scope: the person chips disappear and the data routes get
  `user_id = scope_id` of the space (§56.5). Back in Personal the person's own archive returns.
- nginx needs no new header rule: `X-Brain-Space` passes through to mem0-api, eri-rag-api and
  brain-assist, which verify it. The `/assist/` allowlist adds
  `code/connections/<id>/spaces[/<ws_…>]` (§54.7) for Sistema → Spazi.

### 56.3 Chats and ERI Code in a work space (clients)

- **«+ Nuova chat»** asks for the project (the space's projects, `GET /v1/spaces/{id}/projects`; the last
  one used pre-selected) and *Condivisa con il progetto* (default) or *Privata*. The project's chat folder
  is created on first use (`POST /v1/history/projects {name, brain_project_id}`, §54.3; a `409
  history.project_exists` means it is already there). A small «Senza progetto» link starts a chat with no
  project (the server makes it `private` and flags it `needs_project`).
- **Recenti**: a work row shows its project label (`project.name`), «Senza progetto» for
  `needs_project`, and «Privata». Personal rows have none of these fields and look as before.
- **The open chat**: «Rendi privata» / «Condividi con il progetto» (`PATCH … {visibility}`) when
  `can_manage`.
- **Projects page**: the space's projects without a chat folder are listed too; «Nuovo progetto» creates a
  project of the space (mem0-api) and its folder.
- **ERI Code** (§55): the new-session form offers only *worktree*, lists the folders of the person's
  projects with the project's name, and asks for the visibility (`project` default, `private`); it sends
  `project_id` and `visibility`. Sessions show their project and «Privata»; «Rendi privata» /
  «Condividi» (`PATCH /v1/code/sessions/{id}`) and «Elimina» appear when `can_manage`. Maintenance is
  hidden (personal only).
- **Error codes** shown in the person's language: `code.space_forbidden`, `code.project_required`,
  `code.not_primary`, `code.mode_work`, `code.personal_only`, `code.manage_forbidden`, `code.work_only`,
  `code.project_not_found`, `code.permission_gone`, `space.member_gone`; in the chat
  `space.project_required` / `history.project_required`, `history.forbidden`, `space.not_found`.

### 56.4 The apps' door to the spaces API (brain-assist, `assist/spaces_gateway.py`)

The apps speak only to brain-assist. These routes forward to the same path of mem0-api without `/app`,
**with the app's own bearer token** — mem0-api resolves it to the same person with the same rights. Never
with the service token, never with `X-Brain-Space`, never with an identity header.

| Route | mem0-api |
|---|---|
| `GET · POST /v1/app/spaces` | `/v1/spaces` (§49.2) |
| `GET · PATCH · DELETE /v1/app/spaces/{id}` | `/v1/spaces/{id}` |
| `GET · POST /v1/app/spaces/{id}/members`, `PATCH · DELETE …/members/{uid}` | members (§49.2, `code` §55.7) |
| `GET /v1/app/spaces/{id}/candidates` | §56.5 |
| `GET · POST /v1/app/spaces/{id}/projects`, `PATCH …/projects/{pid}` | projects (§51.2) |
| `GET /v1/app/spaces/{id}/projects/{pid}/members`, `PUT · DELETE …/members/{uid}` | project members (§49.2) |
| `GET · PATCH /v1/app/admin/settings/spaces` | `admin_read_all` (§49.2), server administrators |

- A request without a bearer token (the dashboard's proxied identity) → `403 spaces.bearer_only`: the
  dashboard calls mem0-api through its own `/api/` route.
- Path ids must match `[A-Za-z0-9_:-]{1,80}` (no `/`, no `.`), else `404 space.not_found`; a write's body
  must be a JSON object (`422 request.invalid`).
- Errors keep mem0-api's status and code (5xx → `502 upstream.<status>`), in brain-assist's shape
  `{"error": {code, message}}` plus the `X-Error-Code` header. `204` passes as `204`.

### 56.5 mem0-api

- `GET /v1/spaces` (and `/v1/spaces/{id}`): each space the caller is a member of adds `scope_id` (the
  memory scope its data routes default to, §50.2; `personal:<uid>` → the person). Additive.
- `GET /v1/spaces/{id}/candidates` → `{people: [{user_id, display_name}]}`: active people with a full
  account (`account_type member`) who are not members yet — the invite picker. Owners and admins of the
  space only (`members.write`; a member gets `403 space.forbidden`, a non-member `404`); `422
  space.personal` on a personal space. Names only.

### 56.6 Preferences (owner decisions 1 and 2)

- **Work in the morning brief** — `work_in_brief` in `GET · PUT /v1/agenda/prefs`, a boolean, **off by
  default**, stored in the person's `agenda` block. Stored now; the brief reads it when the work spaces
  have something to say (Phase 2: assigned tickets, work meetings). It never writes to personal memory.
- `/v1/agenda/*` act for the **person** even when a work space is active (in a work space `p.user_id` is
  the work scope, §53.2): the brief and the phone calendar are the person's.
- **Default scope of new skills**: the existing `PUT /v1/skills/settings {default_scope}` (§53.5), now also
  in Sistema → Spazi.

### 56.7 Sistema → Spazi (dashboard; the app's Sistema in 9b)

A section of Sistema, visible to everybody **only with the flag on**:

- the person's spaces with their role; «Crea spazio di lavoro» (default name from the server, «Lavoro»);
- for a work space: rename (owner/admin); whether server administrators can read it (§3.3); **members** —
  invite an existing account (the candidates above), role (an owner names owners, an admin admins and
  members), whole space or some projects, the `code` switch for members, remove; **projects** — list and
  create; **GitHub / Forgejo** — link one of the person's saved connections (`POST
  /v1/code/connections/{id}/spaces`, a link and never a copy, §54.7), or stop using it;
- **the person's preferences**: work in the morning brief, the scope of new skills;
- for a server administrator: **«Gli amministratori leggono tutti gli spazi»** (`PATCH
  /v1/admin/settings/spaces`), with whether the value is the default or chosen.

Guests (external restricted accounts with limits per invite) are refused by the server until Phase 4
(`space.role_unavailable`, `space.guest_phase4`): the page says they come later instead of offering
them. Moving an existing project into a work space is PR 10 (§57).

### 56.8 Tests

- dashboard: `tests/spaces.test.mjs` — switcher visibility, stored/deep-link choice and refusal, header
  only in a work space and never while suspended, colour sanitising, the transport, the work-chat helpers,
  the Spazi model (roles, invitations, member PATCH, linkable connections), the nginx allowlist.
- brain-assist: `tests/test_spaces_gateway.py` — the person's own token and nothing else upstream, a
  second person gets their own answer, errors and codes pass through, ids cannot escape the spaces API,
  the proxied web identity is refused; `test_agenda.py` — `work_in_brief` opt-in.
- mem0-api: `test_spaces_api.py` — candidates (owner/admin only, guests and work scopes never listed,
  404 for a stranger) and `scope_id`.

