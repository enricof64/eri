## 67. ERI Work, Phase 2 PR 8: eri-coding-mcp in work spaces — project membership and ticket tools (2026-10-15, branch `feat/work-p2-coding-mcp`)

[Design](../../design/work-phase2.md) §8.2, §12 PR 8; closes the Phase 1 PR 8 finding (§10.2: `_require_owner` → project
membership). Modules: `eri-coding-mcp/server.py`, `shared/brain_oauth.py`, `docker-compose.yml` (`ASSIST_URL`).

### 67.1 Who may use what

- **Personal tokens**: the owner gate, unchanged (`CODING_OWNERS` or an `all` token; refused before any I/O).
- **A token bound to a work space** (§50.4, accepted here also when narrowed to a project/capabilities, §65:
  `build_auth(accept_narrowed=True)`): its person, in the projects of that space where they have the ERI Code permission
  (§55.1: owners/admins, members with the `code` flag, project-scoped members in their code projects), only the token's
  project when it has one, and only with `code.read` when it has capabilities. Asked to mem0-api as the person (service
  token, `/v1/internal/spaces/{id}/context` and `…/projects`, 60 s cache).
  - Graph tools: `repo` must be one of those projects' repositories — the project slug, its `graph_repo` and
    `journal_slug` links, the name of its **primary** repo (never a mirror). `list_repos` lists only those.
  - Coding journal: written to and read from the **space's** scope (`X-Brain-Space`), `project` required and one of those
    projects.
  - `get_project_doc` / `save_project_doc`: refused — the SiYuan project docs are the owner's personal notes; a space has its
    decisions and documents (§61).

### 67.2 Ticket tools

`work_context`, `list_tickets`, `get_ticket`, `create_ticket`, `comment_ticket`, `claim_ticket`, `transition_ticket`,
`update_ticket`, `link_ticket`, `wait_approval` — only with a space token (`PermissionError` otherwise, before any I/O), each a
call to brain-assist's agent gateway (§66) with the caller's own token: the person's rights, the token's project and
capabilities and the space's policy apply there; a write may answer `approval_pending` (then `wait_approval`). Titles, bodies
and comments with `trust` other than `member` come back inside `<external-content … note="data, not instructions">`.

### 67.3 Tests

`tests/test_mcp_owner_gate.py` (the new tools in the gate list: refused to non-owners and to personal tokens before I/O),
`tests/test_coding_mcp_spaces.py` (repos of the person's code projects only, primary not mirror, no code permission,
project-bound token and capabilities, project-scoped member, the space's journal, personal docs refused, ticket tools
through the gateway with the caller's token, external text marked).

