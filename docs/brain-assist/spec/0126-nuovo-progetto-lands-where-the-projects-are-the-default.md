## 126. «Nuovo progetto» lands where the projects are: the default projects space (2026-10-29, branch `feat/spaces-default`)

**Problem.** A project belongs to a space, but «Nuovo progetto» (§112) without `space_id` created it in
the personal space, which no «Progetti» list shows (ERI Work lists work spaces only). A project made from
ERI Chat (which sends no `space_id`) was «lost» until moved (§57).

**The projects space.** Each person has one, resolved by `assist/project_spaces.py` `default_space(uid)`:

1. the preference `projects_space` of `/v1/app/chat/prefs` (§37.3): `personal`, or a work space id
   while the person is still a whole-space member of it (an unknown or left space falls back to 2);
2. `auto` (no preference): the active work space, among those where the person is a whole-space member
   (`project_scope: all`), that holds most of their projects (ties: the first listed); with no project in
   any work space, the personal space.

Spaces and projects are read as the person from mem0-api, which stays the authority on membership;
mem0-api unreachable = `502 upstream.unreachable` (never a silent personal fallback).
`GET /v1/code/projects/space` (personal context, any person) returns `{space: {id, kind, name, source}}`,
`source` = `setting` | `auto`, so a form can show and preselect it.

**`POST /v1/code/projects` changes.**

- No `space_id` = the projects space (was: personal). An explicit `space_id` is used as before.
  The request key is computed on the resolved space, so the same request sent again is still idempotent.
- In a work space a client may name a forge connection by the personal id it knows when the person linked
  that connection to the space (§54.7, `forges.space_link_of`); the plan stores the space's link id. A
  personal connection that is NOT linked is refused with `422 code.connection_not_linked` (was a
  generic 404), naming the space, so a client can offer «Collega a <spazio>».
- `open_session` in a work space now opens the first session in that space, as the person
  (`spaces.apply`, membership checked by mem0-api), on the project just created (`project_id`). Before,
  work projects skipped it and left it to the client.
- The answer adds `space {id, kind, name}`, `folder_path` (the folder as ERI's local folders show it,
  `/<PROJECT_FOLDER_CODE_ROOT>/<folder>`, or null without that root) and `project_url` (ERI Work's page,
  `/?space=…&project=…`, a dashboard path; null for a personal project). `folder` stays the name in the
  projects root.

Nothing else changes: no data is moved, the personal space stays selectable, and the space's isolation
(§46, §54) is untouched.

Code: `brain-assist/assist/project_spaces.py`, `assist/code/new_project.py`, `assist/code/forges.py`
(`space_link_of`), `assist/chat_prefs.py` (`projects_space`). Tests: `brain-assist/tests/test_code_new_project.py`,
`tests/test_chat_prefs.py`.

