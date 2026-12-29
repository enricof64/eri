## 1008. Project tools in the chat (2026-12-29, branch `vesper-project-tools`)

The assistant can manage projects from a conversation: list them, create one with faces, change its faces, file THIS chat in a
project and link a resource to it. Example: "create a project Business plan with the business plan face, move this chat into it,
and start a business plan". Code: `assist/tools/project_tools.py`. It adds no route and no table: it calls what already exists
(§846 faces, §54 project routes, §126 default space, the chat-history routes of §52/§128).

### 1008.1 Tools

| Tool | Does | Writes |
|---|---|---|
| `project_list` | the person's projects: name, space, faces, id | no |
| `project_create` | `name`, optional `faces` (`code, product, business_plan, client, research, launch, comms, event`), `description`, `move_chat` | yes |
| `project_set_faces` | `project`, then `faces` (the complete set) or `add` / `remove` | yes |
| `project_move_chat` | files THIS conversation in `project` | yes |
| `project_link` | `project`, `kind`, `ref`, `role` (repo only) | yes |

`kind` is one of the link kinds the server already supports (`repo, code_path, graph_repo, chat_folder, journal_slug, siyuan_doc,
nextcloud_folder, calendar, agent_scope, tracker, note_folder, finance_asset, files_ref, notes_ref, wiki_ref`; a test compares
the list with `brain_core.scopes.spaces.LINK_KINDS`). Contacts and tasks are not link kinds today, so there is no tool for them.

### 1008.2 Rules

- **Two steps for every write.** The first call changes nothing and returns a draft (`ctx.confirm`, so the app shows Yes/No); the
  write runs only on a call with `confirm_id` in a LATER turn whose user text is an explicit yes (`mail_rules.is_confirmation`),
  the same flow as `wiki_update`. A draft is single use, valid 10 minutes, and bound to the person and the conversation.
  `project_create` with `move_chat=true` is ONE confirmation for create and move.
- **As the person, in their own reach.** Writes go to eri-brain-api with `as_user` (membership and `projects.write` decided there:
  a guest or read-only member gets a plain "you only have read access" sentence) or through the history routes with the turn's own
  principal. A project is looked up by id, slug or name only among the projects the person reaches: their personal space and the
  work spaces they belong to; inside a work-space chat, that space only. No argument names a person, a space or a conversation.
- **A new project goes where the person's projects go** (§126 default space), or the work space of the current work chat.
- **Nothing is deleted or undone by these tools**: no project delete, a removed face is only removed from the set (seeded
  documents stay, §846.1), no unlink, no move back. They are declared irreversible in `undo_log`.
- **Moving the chat.** The chat folder of the project is found (work spaces are synced first) or created, then the chat is patched
  like the app does. A cross-space move is refused while a turn runs in the chat, so the tool then answers "will move as soon as
  this answer ends" and finishes it in the background (up to 2 minutes).
- Results are short sentences; refusals start with "Not done:".

### 1008.3 Availability

Registered outside `CANONICAL`, in the `projects` pack (chat and pill surfaces; trigger words in English, Italian and French),
with `feature="projects"`: `tools.enabled()` drops all five when `SPACES_ENABLED` is off. Not added to `spaces.SPACE_TOOLS`: in a
work-space chat the tools are refused by the space fence like any tool outside that list.

### 1008.4 Tests and what is verified

`tests/test_project_tools.py`: confirmation (same turn, not a yes, other person, other chat, single use), read-only member refused,
unknown face, ambiguous name, another person's project not found, link validation, deferral of the move, availability with spaces off,
vocabulary equal to `brain_core`, and one run through the real chat-history store (folder created once, chat filed). Not verified:
a live chat on a deployed server and the real eri-brain-api (faked at `brain.*`).
