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

