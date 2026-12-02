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
* Invitation step (§812.4, since the follow-ups): `POST …/shares` leaves the invitation PENDING; the person is added to the
  project members only when they accept.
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

### 812.4 Invitee picker (2026-12-02)

The «Condividi cartella» dialog no longer asks for a typed «Nome utente» (typos): the owner picks the person from a
searchable list. Same dialog for personal folders (§805) and work projects (this section), Android (`ShareFolderSheet`, used
by the chat project page and ERI Work «Add member…») and the web (`shared-folders-ui.js`, chat + Work).

* `GET /v1/history/projects/{id}/share-candidates` → `{people: [{user_id, name}]}`, sorted by name. `{id}` as for `…/shares`
  (folder id or `pr_…`). Needs `SHARED_FOLDERS=1` (404 otherwise) and the folder's owner / a work-project manager (403
  `shared.owner_only` for a member, 404 for a stranger). Only registered, active, **human** users of the install; minimal
  fields: no mail, groups, tokens or roles.
* Excluded: the caller, everyone already invited or a member (personal: `invited`/`active` rows; work: every member of the
  project, whole-space or project-scoped), and, for a **personal** folder, anyone who shares no shared group with the owner
  (the invite would answer 422 `shared.no_common_scope`). The invite itself keeps every check; the list is a convenience, not
  an authorisation.
* Client: a search field filters by display name or user name as you type; a tap selects a row (tap again to clear); each row
  shows display name and user name; the role choice «Può scrivere / Può solo leggere» and «Invita» are unchanged (Invita is
  enabled once someone is selected). After an invite or a removal the list is re-read. Empty list: «Non c'è nessun altro da
  invitare.»; no match: «Nessun risultato.».
* Fallback: only if the list cannot be read (older server 404, network error) the sheet shows the previous free-text field.
* iOS: `ShareFolderSheet` is shared KMP/Compose code, so the picker comes with it where a host shows the sheet (follow-up A,
  no iOS host yet); the iOS check is run by the lead.


### 812.5 Follow-ups done: invitation, memory, instructions

* **Invitation = the shared-folder semantics (§805).** `POST …/shares` on a work project writes a pending row in
  `work_project_invites` (its own table: a pending row must not make the folder count as «shared» for the tool allow-list)
  and pushes the invitee; NOTHING is written to `brain_project_members` yet. The invitee sees it in
  `GET /v1/history/shared-invitations` (the same list and cards as shared folders: `SharedInvitationsList`) and answers with
  `POST …/shared-invitations/{folder}/accept|decline`. Accept joins the project members **as the inviter** (who must still
  manage it; otherwise the invitation is void, 404). Until then the project does not exist for the person (no folder, no chats,
  404). The manager sees the person as `invited` in `GET …/shares`; `DELETE …/shares/{uid}` revokes a pending invitation
  (the invitee may withdraw too = decline); `PATCH` changes a pending role; inviting an existing project member just changes
  the role; a decline can be re-invited. Who may invite is whoever mem0-api says `can_manage`: no name is special-cased
  (Chiara can invite Enrico on her projects).
* **Project memory through the work scope.** `GET/PATCH/DELETE /v1/history/projects/{id}/memories[/{mid}]`
  (`project_memory.py`): the server reads the SPACE scope (the owner of the work folder), keeps only the memories whose
  `metadata.project` is this project and checks every memory it touches. The person's own scope is never read, so a viewer
  never sees the owner's personal memories. viewer reads; writer and manager edit/delete; non-members get 404.
* **Instructions.** `PUT /v1/history/projects/{id}/instructions`: the one managed-folder field a member may change
  (manager and writers). Name, colour, archive and knowledge folders stay the ERI Work project's.
* **Clients.** The project page shows the memory row for work projects (`WorkProjectMemory`, read-only for viewers) and the
  instructions editor for managers/writers; the invitation card says «project». iOS: `IosWorkHost.projectSharing` gives ERI
  Work «Add member…» (the chat project page already shares the Kotlin sheet).
* Left: D (tickets tab for a project with tickets and no link); web memory row for work projects; knowledge folders of a
  managed folder.
