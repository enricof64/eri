## 53. Spaces, Phase 1 PR 6: the space principal and turn assembly (2026-10-14, branch `feat/spaces-p1-turns`)

[Design](../../design/spaces-and-work.md) §2.7, §3.5–§3.6, §9.1 PR 6; owner decision 2 (skill scopes).
Modules: `assist/spaces.py`, `assist/auth.py`, `assist/prompt.py`, `assist/orchestrator.py`,
`assist/skills/`, `assist/memory_end.py`, `assist/mcp_client/broker.py`.
In mem0-api: `GET /v1/internal/spaces/{id}/context?as_user=` (service credential only).

### 53.1 Choosing the space

| Client | How it picks the space |
|---|---|
| Any REST request | `X-Brain-Space` |
| The web chat | the same header, through nginx |
| The apps | the WebSocket `hello.space_id` |

`auth.principal_from_headers` resolves the person first, then `spaces.apply`:

- **Personal space** (no header, `personal:<self>`, or `SPACES_ENABLED` off): **the same principal
  as before**.
- **Work space**: brain-assist asks mem0-api for the context (membership, scopes, name,
  instructions; 60 s cache). The rule is the same as §50.
  - Non-member, or someone else's personal space → `404 space.not_found`.
  - A service credential → `403 space.service`.
  - A project-scoped member → `403 space.project_scoped` (until PR 7 binds chats to projects).
- **The WebSocket**: `ready.profile` adds `space` (additive).

### 53.2 `space_principal`

Built like `shared_principal` (§31, finding 14):

- `user_id`: the work scope;
- `scopes` / `writable`: the space's scopes only (work scope and its `-agents` scope);
- `speaker`: the person;
- `space`: `{id, name, role, instructions}`.

Consequences, with no per-feature code:

- memories, prefetch, `ask_brain`, the journal and documents are the space's;
- **conversations are owned by the work scope**: invisible in Personal, listed with the header;
- MCP servers and owner-only tools follow the work scope's ownership, and so do agents, plus the
  rule below;
- the end-of-conversation memory of a work conversation is written to the **work scope**. It is
  recorded, not skipped as a shared conversation would be.

**Reaching the space's data (fix, 2026-10-15).** brain-assist calls mem0-api and eri-rag-api
with the service token and an explicit `user_id` (`brain.py`). Outside a space those services
refuse a work scope to every caller, the service token included (§50.3, `Actor.deny`), so a
call that names a work scope or its `-agents` scope carries `X-Brain-Space: <that space>`
(`spaces.header_for`): the service credential then narrows itself to that one space (§50.1).
The scope → space map is learnt from every work principal built in the process
(`space_principal`, and `stub` for stored work). A call naming no work scope is unchanged; a
call naming two spaces gets no header and is refused upstream. `SPACES_ENABLED` must be the same
in mem0-api, eri-rag-api and brain-assist (the compose passes it to all three).

### 53.3 Turn assembly in a work space

- **System prompt**: the same identity, **no persona**, a fixed «work» line (the space's name and
  user_id; personal data is unavailable). It is constant per (space, person), so the prompt cache
  holds within a space.
- **Skills**: the speaker's skills whose scope is `work` or `everywhere` (§53.5).
- **The space's instructions**: in the **user message**, as `[Spazio di lavoro: …]` plus a
  `wrap_untrusted` block.
- **Tool block**: identical to the role's (prompt cache, §3.6). What runs is **enforced at
  execution**, like an agent's allowlist (`spaces.SPACE_TOOLS`).
  - Server tools: `ask_brain`, `remember`, `journal_note`, `web_search`, `read_url`, `artifact`,
    `ask_user`, `load_skill`, `timer`.
  - Phone tools: `set_timer` only.
  - MCP/OpenAPI tools: only those of servers the space owns.
  - Everything else answers «strumento non disponibile» and is not executed: mail, home, camera,
    location, contacts, the person's tasks and calendar, background tasks, deep research,
    follow-ups.
  - Prefetch is filtered the same way.
- **Agents**: only those **owned by the space**. A person's agents and the installed presets run as
  plain ERI there.
- **Broker**: the signed identity adds `spc` (space id) and `srl` (role) during a work turn. The
  claims are additive.

### 53.4 Personal: byte-identical

`tests/golden_personal_prompts.json` was produced **on main** by `tests/spaces_golden.py`. It holds:

- the system prompt and the tool block of a REST turn, for an admin with skills and for a person
  without;
- the `assistant`, `couple`, `secretary` and `secretary+availability` variants;
- a shared account's prompt and the skills block.

This branch produces the same bytes, with the flag off and on.

A change that alters the personal prompt on purpose (e.g. §114) regenerates the golden in the same PR:
`REGEN_GOLDEN=1 python -m pytest tests/test_spaces_turns.py tests/test_spaces_stores.py -k identical_to_main`
(from `brain-assist/`), then reviews the diff.

### 53.5 Skill scopes (owner decision 2)

Each skill has a scope, `personal | work | everywhere`, stored per person in
`skill_state.scope` (migration 3 of `skills.sqlite`):

- built-in and install-wide skills: `everywhere`;
- a person's own skills: `personal`, and new ones get the person's `skills_default_scope`
  (`skill_prefs`, initially `personal`);
- the personal prompt lists the skills with scope `personal`/`everywhere`, the work prompt those
  with `work`/`everywhere`;
- `load_skill` follows the same rule.

API:

- `GET /v1/skills` adds `scope` and `custom_scope` to each skill, and `scopes` and
  `default_scope` to the response;
- `PUT /v1/skills/{id}/state` accepts `scope`;
- `PUT /v1/skills/settings` `{default_scope}`;
- in Studio → Skill: a «Dove» select per skill and «Le mie nuove skill valgono in».

### 53.6 The sharing predicate (2026-12-03, branch `fence-sharing-predicate`)

First step of removing the work/personal fence (plan: «projects are the only boundary»). Additive, no behaviour change.

- `brain_core.scopes.spaces.other_readers(members, person, project_id=None)`: the people other than `person` who can read the
  project (or anything of the space) through a live membership. Being invited to the project is enough; a guest and a `service`
  member count; an expired membership does not.
- mem0-api `GET /v1/internal/spaces/{id}/context` adds `shared` (anybody else reads the space) and `private_project_ids` (the
  projects KNOWN to have no other reader). If mem0-api cannot tell: `shared: true`, no private project.
- brain-assist `SpaceContext.shared` / `.private_project_ids` and `spaces.is_shared(p, project_id=None)`. Fail-closed: an older
  mem0-api without the field, a stored principal, a shared account and a shared folder all answer «shared».
- Nothing consults `is_shared` yet: the closed list `SPACE_TOOLS` still applies to every work-space turn. The privacy tests that
  the later steps must keep green are `brain-assist/tests/test_spaces_sharing_gate.py`.


### 53.7 An invitation shares what comes after, or the full history (2026-12-03, branch `fence-share-history`)

Owner decision 03/12: when a project that was solo is shared, the owner chooses whether the new person also gets what was created
before. Default: only what comes after.

- mem0-api: `POST /v1/spaces/{id}/members` and `PUT /v1/spaces/{id}/projects/{pid}/members/{uid}` accept `share_history` (default
  `false`). The cutoff is stored in the membership's `limits.history_from`: `{"*": ISO time}` for a whole-space member, `{<project id>:
  ISO time}` per project for a project-scoped one. `share_history: true` writes none (full history). A second share never moves an
  earlier cutoff later; sharing a project with the full history lifts only that project's cutoff. The member view (full) returns
  `history_from`, and the internal space context returns it for the caller. No migration (`limits` is jsonb).
- brain-assist: `SpaceContext.history_from` (epoch seconds; an unreadable value becomes «tomorrow», fail-closed) feeds `history.Access`.
  `vis_sql` and `sees` hide `project`-visibility chats of the space created before the cutoff, except the member's own. Owners/admins and
  members with no cutoff are unaffected; personal chats are never in scope.
- Web (Impostazioni > Spazi, invite row): a «Share earlier chats too» checkbox, off by default, with a hint that says so.
- **Not covered yet:** memories of the project's `w-` scope and its documents/tickets are not cut by date; the dialog text speaks of chats
  only. Tests: `brain-assist/tests/test_history_share_cutoff.py`, `mem0-api/tests/test_spaces_api.py`, `mem0-dashboard/tests/spaces.test.mjs`.

### 53.8 A personal tool runs as the person, and taints the turn (2026-12-03, branch `fence-person-view`)

Step 4 of the fence-removal plan. Machinery only: `tool_allowed` still refuses personal tools in every work-space turn and
`SPACE_PERSONAL_TOOLS` is `off` by default, so nothing changes until the gate flip (§53.9).

- `spaces.person_view(p)`: the person's own principal (their scope, no space). Personal tools read `principal.user_id`, which in a work turn
  is the space's scope, so they must run with this.
- `spaces.runs_as_person(p, name, project_id)`: true only with `SPACE_PERSONAL_TOOLS=read`, for a name in `PERSONAL_READ_TOOLS`
  (calendar, contacts, home state, location, mail search/read, tasks list, agenda brief: read-only), in a project `is_shared` says is
  not shared. Sends, home control, camera, calendar/task writes and phone actions are never in the list.
- `tooling._exec_tool` runs such a call with a COPY of the context carrying the person's principal (parallel calls of the step keep the
  space's), writes back what the handler assigned, sets `ctx.tainted`, and makes the conversation `private` with `meta.personal_data`.
- Once tainted, a work-space turn refuses `spaces.TAINT_DENIED` (remember, journal_note, artifact, files, skills, tickets, later jobs,
  code tasks): nothing persists into the project. A later turn of the same conversation starts tainted (`turn._tool_context`). End-of-
  conversation memory already skips private work chats (§54.4).
- Tests: `brain-assist/tests/test_spaces_person_view.py`.

### 53.9 The gate: personal read-only tools in a project nobody else reads (2026-12-03, branch `fence-gate-flip`)

Step 5 of the fence-removal plan. `SPACE_PERSONAL_TOOLS` (brain-assist env, `off` | `read`, default `off`; compose and `.env.example`).
With `read`, `spaces.tool_allowed` also allows `PERSONAL_READ_TOOLS` (§53.8) for a work-space principal, when ALL of these hold:
the space is not shared (`spaces.is_shared`: no other live membership, §53.6), the member is not project-scoped, the turn is attended
(`unattended=False`; background tasks and scheduled runs pass `unattended=True` and never get them) and it is not a phone tool. A call
then runs as the person and taints the turn (§53.8). A backstop in `_exec_tool` refuses a personal tool for a work-space principal that
does not go through that path (no session, shared space, flag off), so a personal tool can never read the space's scope.
Closed on purpose: sends, home control, camera, calendar and task writes, phone actions, and a private project inside a shared space (v1
decides per space, not per project). Adding a member closes the gate on the next context read (cached 60 s; the backstop asks again at
execution with an uncached `fresh_unshared` check). Tests:
`brain-assist/tests/test_spaces_personal_gate.py`.

### 53.10 The work prompt follows the gate (2026-12-03, branch `fence-prompt`)

Step 8 of the fence-removal plan. With `SPACE_PERSONAL_TOOLS=read`, a turn in a project nobody else reads (`prompt.solo_project`: not
project-scoped, `is_shared` false) gets `WORK_SOLO` instead of `WORK` (§53.3): it says the model MAY read the person's calendar, contacts,
mail, home state and position with the read-only tools, that what it reads stays in the chat (nothing can be saved to the project afterwards,
§53.8), and that sends and changes belong to the Personal space. The person's persona is added last, as in a personal turn. Shared projects,
unknown sharing, project-scoped members and the flag off keep §53.3 byte for byte. Tests: `brain-assist/tests/test_prompt_solo_project.py`.

### 53.11 Cloud keys and forge connections follow the sharing (2026-12-03, branch `fence-keys-forges`)

Step 7 of the fence-removal plan.

- **Cloud keys** (§73.2, §73.9): with `SPACE_PERSONAL_TOOLS=read`, `model_registry.may_use` also lets the key OWNER's own turn use their personal
  key in a work scope that `spaces.scope_is_solo` says is unshared, without the administrator's «all projects» switch. `scope_is_solo` is learnt
  from each principal built for the scope (unshared, not project-scoped, not a stored principal) and never persisted: unknown, shared or flag off
  = false. A member of the space never gets the key; a key owned by the space (a project key) is unchanged; spend, budget, the paid-model
  confirmation and `byok_allowed` apply as before. Staleness is bounded by the context cache (60 s) and by the next request rebuilding the principal.
- **Forge connections** (§54.7): no code change, on purpose. A person already links a saved connection to a project (`linked_from`, the token is read from
  their own row at use time), and that is what a solo project uses; reading a personal token directly in a work turn would add a path with no benefit.
  A shared project still uses only the project's linked connection, never a member's.
- Tests: `brain-assist/tests/test_keys_all_projects.py`.

### 53.12 The personal memory view of solo projects, and the invitation cutoff on project memories (2026-12-03, branch `fence-memory-view`)

Step 9 of the fence-removal plan (owner decision 03/12: the memories of a project nobody else reads count as the person's own, labelled with the project).

- **View.** With `SPACE_PERSONAL_TOOLS=read`, `ask_brain` in a PERSONAL turn adds a section «From the person's own projects», filled by
  `spaces.solo_project_hits`: for each work space the person is in whose context says `shared: false` (and is not project-scoped), a memory search of that space's
  scope, each hit labelled `source_project` (space id, project name). Nothing is copied or merged: the rows stay in the project's `w-` scope, the gate is evaluated
  on every call, so a project that gets a second reader drops out at once; unknown sharing (an older mem0-api) is not in the view. Never in a work-space turn or
  a shared account's turn. Memories only for now (documents and journal of the project are not part of the view).
- **Cutoff.** A whole-space member invited without the full history (§53.7, key `*`) no longer gets what the project holds from before the invitation in `ask_brain`
  (full and fast lanes): `spaces.drop_before_cutoff` keeps rows dated AFTER the cutoff day, and drops rows with no date (fail-closed). A project-scoped member never
  reads the space-wide memory at all (§54.4). Documents and tickets are still not cut by date: the invite dialog says «chats» only.
- Tests: `brain-assist/tests/test_spaces_memory_view.py`.
