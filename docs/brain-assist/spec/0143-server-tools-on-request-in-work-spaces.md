## 143. Server tools on request in work spaces (branch `feat/code-host-spaces`)

Since ADR 0008 / §126 every project lives in a work space, so every ERI Code session on a project was a work-space
session — and those never touched the host (§55). A session on a self-hosted app (deploy = `git pull && docker build
&& docker compose up -d` on the server) could not update its own deployment and sent the owner to open a `server`
session and paste a command. Same class as Full-auto in spaces (§134). Now:

- **On request, in a work space too.** The §27.9 flow (agent `enable_host_tools(reason)` or the app's «Accesso al
  server…» → phone approval → per-session grant) works in a work-space session when the PERSON driving it is an
  **owner/admin of the space** AND the **server's owner**: in `CODE_HOST_OWNERS`, or — when that is empty —
  `CODE_FULL_ACCESS_OWNER` with `CODE_FULL_ACCESS` on; otherwise nobody. Host tools are root on the owner's server:
  never for another member, whatever their role.
- **Default stays off** in a work space (no §25.22 «on from the start»); `host_always` keeps its rule: the
  `CODE_HOST_PROJECTS` projects (`server`) in the personal space only. Inside an enabled session every host action
  still follows the mode's ask list (§27.4–§27.8, §97).
- **Who drives, as code-runner sees it.** brain-assist sends `meta.viewer` and `meta.space_manager` (the role)
  when it opens a work session, `driver` + `driver_manager` with every message a member sends (`POST
  /sessions/{id}/message`), and `manager` with the host-access dry run and the approved grant (`POST
  /sessions/{id}/host-access`; kept in the approval's payload). The app's request also makes the asker the session's
  driver (`drive`), so the following host actions ask THEIR phone.
- **The grant is the person's.** `meta.host_grant.by` must be the current driver for the grant to apply
  (`host_grant_applies`): when another member drives the session the server tools are off for them
  (`host_access.state: unavailable`, every host call refused), and back on if the owner drives again while the
  grant is valid. A grant in a space also records the asker as `viewer`.
- **Agent guidance.** When it may ask (`host_request`), the session's system prompt carries `HOST_REQUEST_NOTE`:
  deploys/updates of the project on the server, its containers, files outside /work → call `enable_host_tools`
  itself; never tell the user to open another session (e.g. `server`), paste a command or run it by hand. The tool's
  description (eri-pi `gate.ts`) says the same. A refusal names the reason (`host_request_problem`).

Not in this section: an ERI Chat tool that opens an ERI Code session on a project with a task
(«subagent style», `code_task(project, task)`), asks the phone to start it and returns the result to the chat (§144).

Tests: `code-runner/tests/test_host_spaces.py` (default off in a space, owner/admin + server owner may ask, member
and non-owner admin refused without a card, the full-access fallback, agent request → approval → grant → host read,
grant stops when another member drives, the role given by the app, `server` unchanged, the prompt note, the API
`manager` field), `code-runner/tests/test_host_access.py` (work-space case now with the role),
`brain-assist/tests/test_spaces_code.py::test_server_tools_on_request_in_a_space` (meta, `driver` on messages,
role to the dry run and to the approved grant, the asker becomes the driver).

