## 65. ERI Work, Phase 2 PR 6: MCP tokens bound to a project, with capabilities (2026-10-15, branch `feat/work-p2-token-project`)

[Design](../../design/work-phase2.md) §8.2, §12 PR 6. Migration `0009_token_binding` (+ rollback). Modules:
`brain_core.scopes.spaces` (`bind_project`, `resolve_active_space(bound_project=)`), `brain_core.auth` (`Actor.bound_project`,
`Actor.capabilities`, `capabilities.py`, the check in `deps`), mem0-api (`server.py` tokens, `spaces.py`), brain-assist
`auth.py`, `shared/brain_auth.py`.

### 65.1 Minting

`POST /v1/mcp-tokens/` with `space_id` (§50.4) also accepts:

- `project_id`: ONE project of that space the issuer reads. A project-scoped member may now mint a token for one of their
  projects; without `project_id` they still cannot (`space.project_scoped`). Unknown or unreadable → `404
  project.not_found`.
- `capabilities`: a non-empty subset of `memory.read · memory.write · tickets.read · tickets.write · docs.read · docs.write ·
  code.read` (`422 token.bad_capabilities`).
- Either without `space_id` → `422 token.binding_needs_space`. The answer, the token list and the verify add `project_id`
  and `capabilities` only when set (additive); plain tokens are written exactly as before (no 0009 column).

### 65.2 Using

- **Project**: the person's membership is narrowed to that project (`bind_project`): inside it their rights there (their
  project role; a whole-space owner/admin → `admin`, a member → `member`); outside it nothing; space-wide only what a
  project-scoped member keeps (no members, settings or audit). Memories, documents and every space/project/ticket route
  follow (the same rules as a project-scoped member, §51.5, §58.4).
- **Capabilities**: every request is matched to the capability it needs (`brain_core.auth.capabilities.needed`); a route
  outside them, or that maps to none (users, members, admin, agent memory…), answers `403 token.capability` (fail-closed).
  `/v1/me`, `/v1/spaces`, `/health` always answer.
- **Verify**: the binding is re-checked against the registry every time: a project that is gone or no longer readable by the
  person makes the token invalid at once (`token.project_gone` on the routes).
- **Where narrowed tokens work**: mem0-api, eri-rag-api and agentmemory-gateway (through `brain_core.auth`). brain-assist
  refuses them (`403 auth.narrowed_token`) until its agent gateway (PR 7); the MCP servers through `shared/brain_auth.py`
  refuse them unless they opt in (`BrainTokenVerifier(accept_narrowed=True)`, eri-coding-mcp in PR 8). Their claims now
  carry `space_id`, `created_by`, `project_id`, `capabilities` when set.

### 65.3 Storage

`mcp_tokens.project_id text`, `mcp_tokens.capabilities text[]`, both nullable (NULL = no narrowing). mem0-api applies 0009 at
start when missing (read-only probe first). The verify falls back to the 0006 and pre-0006 statements on older schemas.

### 65.4 Tests

`brain_core/auth/test_capabilities.py` (route → capability, `bind_project`), `brain_core/db/test_token_binding_migration.py`,
mem0-api `test_token_binding.py` (minting rules, a project token narrows an owner, capabilities refuse a write and unmapped
routes, a gone project kills the token), `pg_token_check.py` (real Postgres via `db-migration-rehearsal.sh 0009_token_binding`:
mirror, insert/verify of narrowed, plain space and legacy tokens, rollback identical), brain-assist `test_auth.py`, `tests/`
`test_brain_auth.py`.

