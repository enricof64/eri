## 805. Shared chat folders (2026-12-01, branch `track-shared-folders`)

A person shares one **chat folder** (a «Project» in ERI Chat) with another user of the
same server, for example a couple. Both see the same chats in it and both can write in
them. This is NOT ERI Work (work spaces have their own membership, §46-§57, §98) and NOT
the shared account `family` (§16.6, §31: every member of the group sees every chat).
A shared folder is chosen per folder, per person, by invitation.

Behind the flag `SHARED_FOLDERS` (default off). Off = every folder behaves as private
exactly as today; the new rows are ignored, nothing is migrated back.

### 805.1 What is reused, what is new

| Need | Reused | New |
|---|---|---|
| Who may read/continue a chat | `history.service.Access`, `sees()`, `folder_visible()`, the `vis_sql`/`folder_sql` clauses | `Access.shared_folders` (folder id -> role), one extra clause |
| Which scope the assistant runs with | `auth.shared_principal(speaker, group, reg)` (§31 finding 14): shared scope only, the writer is `speaker` | a branch keyed on the FOLDER, not on the conversation owner |
| Memory is never closed from a shared chat | `memory_end` skips a principal with `speaker` (`skipped_shared`) | nothing |
| Billing, caps, model choice | `paid_models`/`model_registry` key on `speaker or user_id` | nothing (the author pays, §805.6) |
| Authorship per message | `messages.sender` (`{name, id}`), already in `public_message` | set for shared-folder turns |
| Chat marking | migration 10 columns `conversations.author`, `conversations.visibility` | the value `visibility='folder'` |
| Closed list of tools | `spaces.tool_allowed()` hook, called from `tooling._agent_ok` | `SHARED_FOLDER_TOOLS` |
| Pin/archive per member | `conversation_user_state` | nothing |
| Push | `notify.notify`, `notify_owner.OWNER_BY_SOURCE`, `dedupe_key` | two sources |
| Registry users, groups, memberships | `brain.registry()` (`users[*].memberships`, `kind: shared`) | nothing |
| Copy a chat to another account | `history.service.export_conversation` + `import_document` | nothing |

One migration is unavoidable: `projects` has no `meta` column, so the §447 trick
(JSON in an existing column) does not apply. Migration 14 is **additive** (two new tables, no
column changed, an older image ignores them).

### 805.2 Data model

```
shared_folder_members (            -- migration 14
  folder_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id   TEXT NOT NULL,         -- registry id of the member (never the owner)
  role      TEXT NOT NULL,         -- 'viewer' | 'writer'
  status    TEXT NOT NULL,         -- 'invited' | 'active' | 'declined' | 'revoked' | 'left'
  scope     TEXT NOT NULL,         -- the shared group the folder's assistant runs with
  invited_by TEXT NOT NULL, invited_at REAL NOT NULL, answered_at REAL, updated_at REAL NOT NULL,
  PRIMARY KEY (folder_id, user_id))
shared_folder_audit (id, folder_id, at, actor, action, target, detail JSON)
```

- The **owner** is `projects.owner` and is not a row. The folder and all its chats stay
  owned by the owner (`conversations.owner = projects.owner`), which keeps the invariant of
  `_check_project_target` and every owner-keyed store (attachments, artifacts) in one place.
- A chat created in an active shared folder carries `visibility='folder'` and
  `author=<person who created it>`.
- A folder is **shared** while it has at least one `invited`/`active` row. Only user folders
  (`kind='user'`) can be shared: system folders (secretary), folders of a work space
  (`space_id` set) and ERI Work managed folders (`brain_project_id` set) are refused (409
  `shared.folder_not_shareable`).
- `scope` is a shared group (`kind: shared` in the registry) that the owner AND the invitee
  are both members of. It is chosen by the server when inviting (`SHARED_FOLDERS_SCOPE`
  preferred, default `family`, else the first common group in alphabetical order). **No common group: the invitation
  is refused** (422 `shared.no_common_scope`) and nothing is guessed. Everyone in a shared
  folder must be in that group when they accept (re-checked at every turn: a member removed
  from the group gets no memory scope and the turn is refused with `shared.scope_gone`).
- Limits: at most `SHARED_FOLDERS_MAX_MEMBERS` (default 5, owner included) per folder;
  at most `SHARED_FOLDERS_MAX_PER_USER` (default 10) folders SHARED BY one owner; at most 20
  open invitations per person. 409 `shared.limit` otherwise.

### 805.3 Lifecycle and API

All routes under `/v1/history/shared-folders` and answer 404 when the flag is off
(`/v1/history` `info` reports `shared_folders: bool`). Callers never address anyone by a
free-text name: the invitee is a registry user id of an active human user other than the owner
(422 `shared.invalid_user`).

| Route | Who | What |
|---|---|---|
| `POST /projects/{pid}/shares` `{user_id, role}` | owner | Create an invitation (status `invited`), notify the invitee. Re-inviting a `declined/revoked/left` row reopens it. |
| `GET /projects/{pid}/shares` | owner, any active member | Members and their roles/status (the owner sees pending and closed rows, a member sees active ones). |
| `PATCH /projects/{pid}/shares/{uid}` `{role}` | owner | Change role (`viewer`<->`writer`). |
| `DELETE /projects/{pid}/shares/{uid}` | owner (revoke, any time) or the member themselves (leave) | Close the row (`revoked` / `left`). |
| `GET /shared-invitations` | the invitee | Their pending invitations (folder name, who invited, role). |
| `POST /shared-invitations/{pid}/accept` / `.../decline` | the invitee | Only the invitee can answer; an invitation is not usable until accepted. |

Rules: an invitation does nothing until accepted (no read access while `invited`). The owner can
revoke at any time, also a pending one. A member can always leave. A `viewer` reads; a `writer`
reads and writes. Only the owner renames/archives/deletes/re-shares the folder (403
`shared.owner_only`).

### 805.4 Chats, who can do what

- **Create**: owner and `writer` create chats in the folder (`POST /conversations` with
  `project_id`; clients create the chat first, the turn then references it). The chat is
  stored under the folder owner, `author` = the creator, `visibility='folder'`. A `viewer` gets
  403 `shared.read_only_role`. **Temporary chats cannot live in a shared folder**: a temporary chat
  (§713) has no conversation row and no folder at all, so it cannot be filed there; nothing in this
  feature changes that.
- **Existing chats** of the owner that were in the folder before sharing ran with the owner's
  personal scope. They have no `visibility='folder'`: they are **never exposed** to members.
  Moving an existing chat into a shared folder is refused (409 `shared.move_in_refused`): start a
  new chat or ask in the folder. Moving a folder chat out is for the owner only.
- **Read** (list, get, messages, search, export, attachments, artifacts, context, turn status):
  owner and active members, only chats with `visibility='folder'` for members. Anyone else:
  404, never 403, never a count.
- **Write** (turn, regenerate, offline-turns, branch switch, promote, second opinion, condense,
  title): owner and active `writer`. `viewer`: 403 `shared.read_only_role`.
- **Rename/file/delete/restore a chat**: the owner, and a writer for the chats they authored.
  Delete goes to the shared trash (§74), so the other person can restore only if they may
  delete it.
- **Pin/archive** are per member (`conversation_user_state`).
- **Authorship**: every user message of a folder chat stores `sender = {id, name}` of the
  person who wrote it, and `public_message` returns it; clients show it per message.
- **Folder settings** a member can see: name, icon, colour, instructions (the owner is told in
  the UI that instructions are visible to members). `knowledge_folders` (the owner's
  Nextcloud/local documents) and `default_agent_id` (a personal agent) cannot be set on a shared
  folder and a folder that has them cannot be shared (409 `shared.folder_has_sources`): they
  read the owner's connectors for anyone's turn.
- **Unshare/leave**: the folder and the owner's chats stay with the owner. Chats a leaving or
  revoked member AUTHORED are **copied** to that member (export/import, unfiled, titled as
  before, `meta.from_shared_folder`) so they keep what they wrote; the original stays in the
  folder. Nothing is deleted. Deleting the folder asks the same question the folder delete
  already asks (§16); members are told and keep their copies.

### 805.5 Privacy: what the assistant may do in a shared chat

The hard part. A turn in a shared folder runs for **everyone in the folder**, so it runs as
a shared turn, whoever writes, **the owner included** (the branch is keyed on the folder, not
on `conversation.owner`):

1. **Scope**: `auth.shared_principal(speaker, scope, reg)`: memories read and written are the
   shared scope's; the person's persona, personal memories, journal, mail, finance, health, CRM,
   documents, photos, location and calendar are never loaded. Memories written from the chat
   (`remember`, `journal_note`) go to the shared scope. The end-of-conversation memory is not
   opened (`skipped_shared`).
2. **Closed tool list** (`SHARED_FOLDER_TOOLS`, enforced at execution like `SPACE_TOOLS`):
   Brain memory/documents of the SHARED scope (`ask_brain`, `remember`, `journal_note`), web
   (`web_search`, `read_url`, `deep_research`, `research_status`), artifacts, file conversion and
   office files, `python`, `ask_user`, `load_skill`, `mostra_ui`, offline wiki. Everything else
   is refused (`tool.not_offered`): mail, home, camera, location, health, finance, contacts,
   tasks, calendar, the person's phone, ERI Code, browser, MCP and OpenAPI servers (§31.3-31.4:
   they would answer with one person's credentials in a transcript both read).
3. **Agents**: the chat runs plain ERI (as in a work space); personal agents and their
   instructions are dropped, a chat's `meta.agent_id` is ignored.
4. **Per-message opt-in** (`share_tools: ["tool", ...]` on the turn): an author may enable a
   personal tool for ONE message; the UI first shows «visible to everyone in this folder». The
   tool runs only if it is in `SHARED_FOLDERS_OPTIN_TOOLS` (default empty) and then with the
   author's own credentials (`caller.acting_user`, §31.1), never the other person's, and the
   message is stamped `meta.shared_optin`. **Not implemented in this PR** (default list empty,
   the field is rejected 422 `shared.optin_unavailable`): the closed list is the safe default.
5. **Prompt**: the existing shared-conversation block names the writer («X is writing») and tells
   the model it has no access to anyone's personal data and may suggest asking in a private chat.
6. **Limits stay each person's**: the assistant call is billed and capped to the message
   AUTHOR (`speaker`): model choice, paid-model confirmation, BYOK keys, quotas. Sharing never
   raises anybody's caps and never touches their access settings, groups or tokens.
7. **Background work** of a folder chat (follow-ups, tasks, timers) is stored with the shared
   account's principal (`user_id` = the shared group, `speaker` = the author), exactly as for a
   shared account's chat (§31 finding 14): never the person's own scope.

### 805.6 Notifications and sync

No cross-user live bus (`livebus` is owner-only on purpose). Sync = **push + refresh**: the
list/get endpoints are the source of truth, `updated_at` orders them.

- New sources `shared_folder:invite` (to the invitee), `shared_folder:answer` (to the owner, on
  accept/decline/leave) and `shared_folder:message` (to the other active members when a message
  is recorded) are rows of `OWNER_BY_SOURCE` -> app `chat` (one event, one app: ERI Chat).
- Never to the author of the event. `fallback=False` (never WhatsApp), `dedupe_key` =
  `sf:<chat id>:<5-minute bucket>` for messages, so a burst is one push; the body never contains
  the message text (title = folder name, body = «new message from X»).

### 805.7 Listing, search, export

Every read path applies the same reach (`Access.shared_folders`): `list_conversations`,
`category_counts`, `search` (both the FTS and the title query), `list_trash`, export of one chat
and of everything (an account export contains the person's own rows and the folder chats they
authored, never the other person's), `/spaces/conversations`, attachment and artifact routes
(they resolve the chat through `readable()`), the context/turn endpoints. A stranger, a member
with a closed row and the flag off all get 404.

### 805.8 Audit, rollback

`shared_folder_audit` records invite, accept, decline, role change, revoke, leave, unshare-copy,
refused attempts of a stranger. Rollback: `SHARED_FOLDERS` off. Folders behave as private
(members no longer see them; the owner still has everything), no data to revert; the tables stay
and are used again when it is switched on.

### 805.9 Clients

The contract above is client-independent (plain JSON, no client-specific field). It works on
ALL platforms, in the same PR as separate commits: Android and iOS through the shared Kotlin
(`core/chatui`: model, API client, share sheet, member list with roles, invitation accept/decline
screen, per-message author label, «visible to everyone in this folder» banner), the web chat and
the desktop app (Tauri reuses the web UI, so one implementation) in `mem0-dashboard`. Strings
are in the i18n catalogues, English source plus Italian (`i18n/`), never hardcoded.
The Projects screens are being redesigned on another branch (`track-projects-ui`): the hooks are
two small components in new files, the «Share…» entry of the page's ⋮ menu and the «Shared with
…» chip under the title; they are wired in after that branch merges.

### 805.10 Tests and what is not done

Offline tests (fake model): `brain-assist/tests/test_shared_folders.py` (ACL for
owner/writer/viewer/stranger, accept flow, revoke/leave and the copy, limits, temporary-chat and
move-in refusal, privacy of tools/scope/agents, authorship, notifications deduped). Not done on
purpose: live streaming between members, the per-message tool opt-in (§805.5.4), screens that cannot be checked on a device (see the PR),
sharing with more than the registry's users (no links, no guests).
