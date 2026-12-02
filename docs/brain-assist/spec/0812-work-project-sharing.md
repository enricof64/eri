## 812. Work project sharing and progressive project capabilities (2026-12-01)

Decision of the owner: every folder is a project; a project's capabilities are PROGRESSIVE and derived from what is
linked to it. Sharing and members are base capabilities.

### 812.1 Sharing ONE work project with a person

One source of truth: `brain_project_members` (the ERI Work «Membri» model, mem0-api). No third table.

* `POST/GET/PATCH/DELETE /v1/history/projects/{id}/shares[/{uid}]` (the shared-folder routes, §805) now also serve a
  **work** chat folder (`space_id` + `brain_project_id`). `{id}` is the folder id or the Brain project id (`pr_…`), so
  ERI Work and the web Work UI use the same routes without knowing chat folders. They delegate to
  `…/v1/internal/spaces/{sid}/projects/{pid}/members[/{uid}]?as_user=` of mem0-api (same rules as the public
  `/v1/spaces/{sid}/projects/{pid}/members`).
* `PUT …/members/{uid}` takes `{role, join}`: with `join=true` a person who is not in the space joins as a
  **project-scoped** member (`project_scope=selected`, role `member`) of THIS project only; an existing whole-space member
  is never touched. They see that project's folder and chats in `/v1/history/spaces/*` and nothing else of the space
  (`history.service.sees` / `folder_visible`). `DELETE` prunes: a person who joined only through shared projects leaves the
  space with the last one. A person can always leave a project.
* Roles: viewer = `guest_readonly`, writer = `member`. `GET` answers `role: owner` when mem0-api says `can_manage`
  (space owner/admin): that is how `isOwner` is true for the owner whatever the folder's `owner` column (the work scope).
* No invitation step: ERI Work has always added people directly. The person gets a push (`brain://chat/folder/{id}`) and
  the project appears in ERI Chat on the next list. (Personal folders keep the invite/accept flow of §805.)
* Sharing a project NEVER adds the person to the space. Personal folders: unchanged.
* Needs `SHARED_FOLDERS=1` (the clients read `GET /v1/history → shared_folders` to offer it).

### 812.2 Capabilities from links

`brain_core.scopes.spaces.project_capabilities(links)` is the only definition: `{code, architecture, maps, tickets, board}`.
A code base (`repo`, `code_path`, `graph_repo`) adds code, architecture, maps, tickets, board; a `tracker` link adds tickets
and board. Always present (no flag): chats, instructions, memory, files and wiki pages, sharing and members.
mem0-api sends `capabilities` on every project; brain-assist copies it on work chat folders (`work_folders.CAPS`, filled by
every sync). Clients only read it (Kotlin `ProjectCapabilities`, web `work/model.js tabOffered`); **absent = unknown = show
everything** (old server). ERI Work hides the Tickets / Code / Architecture / Maps tabs without them; the chat project page
shows the Work entry only with them.

### 812.3 Gates (checklist) and follow-ups

Restored: chat project page «Share…» and «Shared with» chip (work projects); ERI Work «Add member…» (Android; same sheet);
web chat «Condividi…» and web Work «Add member…» (same dialog).
Left on purpose (each needs a space-scoped API, not a flag): 1. project memory row (`spaceId == null`: the personal
memory API would list the viewer's PERSONAL memories); 2. custom instructions of a managed folder (saved on the folder,
the project's own instructions live in mem0); 3. knowledge folders of a managed folder (the project's folder links);
4. name/colour/archive of a managed folder (the project's). Follow-ups: A. iOS «Add member…» (no host sharing yet);
B. project memory via the work scope; C. invitation/accept for work shares if wanted; D. ticket tab for a project that
has tickets but no link; E. rename the «Work» toggle/«Lavoro» wording in the page to come from capabilities everywhere.
