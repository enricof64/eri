## 128. The space comes from the project: no client «enters» a space to reach one (2026-10-29, branch `feat/spaces-derive`)

**Why.** A project is the unit and the space is a property of it (§126). Clients still had to send
`X-Brain-Space` to reach one work project's chat or session, so each of them kept an «active space».
The server now derives the space from what the request names; mem0-api stays the authority on
membership, never the client.

**Resolver.** `assist/project_spaces.py`:

- `space_of(uid, project_id)`: the space holding a Brain project among the spaces the person reads it in
  (`brain.person_spaces` + `brain.space_projects`, as the person), cached 60 s per (person, project) and
  dropped by a move (§57, `project_move._forget_caches`); None when the person reaches no such project.
- `narrow_for_project(p, project_id, required=)`: without a space on `p`, narrows it to the project's
  space (`spaces.apply`: membership checked by mem0-api, 404 for a non-member); with `required`, an
  unknown project is `404 code.project_not_found`. Already in a space: unchanged when the project is
  there; `409 space.project_mismatch` when the person reaches it in another space; otherwise unchanged
  (the route answers as before).
- `spaces.narrow_to(p, space_id)`: the same rule for a resource whose space is stored locally (a chat
  folder, a conversation): a personal principal is narrowed; a request in another space is a 409.

**Where it applies.**

| Request | Derived from |
|---|---|
| `POST /v1/code/sessions` with `project_id` | the Brain project (was `422 code.work_only` from the personal context) |
| `POST /v1/history/projects` with `brain_project_id` | the Brain project |
| `POST /v1/history/conversations` with `project_id` | the chat folder's `space_id` |
| `POST /v1/assist` with `conversation_id` | the conversation's `space_id` |
| first session of «Nuovo progetto» (§126) | the created project |

`X-Brain-Space` still works and is still how lists and the WebSocket (`hello.space_id`) pick a space;
sending it is no longer needed for the requests above, and a header that disagrees with the project is
refused (409) instead of silently acting elsewhere. `visibility` alone stays work-only. The work hub,
work status and tracker routes already carry the space in their path (`/spaces/{space_id}/projects/…`)
and are unchanged. The personal space's behaviour and prompts are unchanged (goldens identical).

Code: `brain-assist/assist/project_spaces.py`, `assist/spaces.py` (`narrow_to`), `assist/code/routes.py`
(`create`), `assist/history/routes.py`, `assist/main.py` (`/v1/assist`), `assist/project_move.py`. Tests:
`brain-assist/tests/test_spaces_derive.py`, `tests/test_spaces_code.py`.

