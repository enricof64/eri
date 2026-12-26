# One verdict for MCP tokens (`brain_core.auth.tokens`)

An `sbmcp_…` bearer is turned into a verdict (`valid`, `allowed_scopes`, `writable_scopes`,
`primary`, `person`, the space, project and capabilities it is narrowed to) in ONE place:
`packages/brain_core/auth/tokens.py`.

| Who | Lookup | Then |
|---|---|---|
| eri-brain-api `/v1/mcp-tokens/verify` (the MCP servers call it) and its own actor resolver | `fetch_row(conn, hash, touch=True)`: stamps `last_used_at` | `verdict(row, registry(), …)` |
| eri-rag-api's actor resolver (`_verify_token`) | `fetch_row(conn, hash, touch=False)`: read only, the table is eri-brain-api's | `verdict(row, registry(), …)` |

`verdict()` is a pure function of the token row and the registry snapshot. Caching (60 s,
`ERI_AUTH_CACHE_TTL_S`), the concurrency cap and the 429 for floods stay in each service.
`shared/rest_auth.py` (the bearer middleware) still reads only the scope: it decides "may this
token call this route at all", the verdict decides "as whom, on which data".

## What changed for eri-rag-api (corrections, declared)

Before, eri-rag-api had its own copy of the verdict. A differential run of both copies over the
vectors of `shared/authz-golden/verdicts.jsonl` found eri-brain-api's copy unchanged by the move
(72 of 72 identical) and eri-rag-api's different in 28 of 78. All the differences are now gone,
on eri-brain-api's side, which is the answer the MCP servers already received:

1. **An unbound personal token reaches the agent scopes its person owns** (`bob` → `bob-agents`),
   to read and to write. eri-rag-api left them out, so the same token could read an agent's
   documents through the Brain MCP and got a 403 on eri-rag-api.
2. **A grant that names a work scope never reaches a personal token.** eri-rag-api expanded every
   active grant: a `member` row on a work scope or a `reader` row on a work agent scope ended up in
   `allowed_scopes` (work scopes are reached only through the space, SPEC §50).
3. **An agent token is its own scope only.** eri-rag-api added the agent's groups (`bob-agents` →
   `family`).
4. **A capture token (`code.capture`) whose scope is a work scope is invalid**, as a capture token
   for an unknown or deactivated person already was. The minting route never issues one.
5. **An `all` token on a registry with no primary person speaks for `BRAIN_DEFAULT_USER`**, not for
   `""`. The actor resolver already fell back to it, so no request changes.
6. **An invalid token is `{"valid": false, …}`** instead of `None` in eri-rag-api. Both are a 403
   from the actor resolver; only the internal return type changed.

Since migration 0037 the ladder has one more rung on top (`idle_days`, `first_used_at`: an idle token is not returned, the touch
also stamps the first use and answers it as a 7th column that the verdict ignores; `ERI_TOKEN_IDLE_CHECK=0` drops the idle predicate;
see mcp-token-model.md). Unchanged: the SQL and its fallbacks for databases without 0006/0009, the bound-space rules,
deactivation, capabilities, the 60 s caches.

## Vectors

`shared/authz-golden/gen.py` writes `verdicts.jsonl` (token row + registry → verdict) and
`actors.jsonl` (headers → Actor or status/code). CI regenerates them and fails on a difference
(`python3 shared/authz-golden/gen.py --check`). A change to the verdict or the resolver commits
the regenerated files with it; a second implementation (a Rust `eri-authz`) must reproduce them.
The rest of the §7.1 matrix lives next to them, one file per layer (`authz_matrix.py` defines the cases,
`authz_harness.py` runs one case against the production code, `registries.json` holds the registries, token rows,
sessions and front-door table the cases name, so a second implementation can replay them alone):

| File | Layer | Covers |
|---|---|---|
| `credentials.jsonl` | resolver | proxy secret x trust x allow_unsigned, `AuthConfig.from_env`, LAN origin x every credential, token limits (512/513, non-ASCII, header spelling), the read-only token, the Actor's own rules, capability narrowing |
| `impersonation.jsonl` | resolver + `impersonation.check` | the session (valid, dead, crashed store, wrong credential), the hard limits per method and path |
| `members.jsonl` | resolver | work-space roles, whole-space and project-scoped members, expired or malformed memberships, bound tokens, tokens bound to a project, the service credential choosing a space |
| `frontdoor.jsonl` | `shared/rest_auth.py` | `REST_AUTH_MODE` off/log/enforce x token kind x method and path, `BRAIN_REST_TOKEN_RO`, `MAX_TOKEN_LEN`, non-ASCII header bytes, capture-only tokens, failure floods |

`packages/brain_core/auth/test_authz_golden.py` replays every case and pins the important answers by hand;
`eri-rag-api/test_authz_golden.py` replays the resolver cases through eri-rag-api's own resolver subclass.
Differences found between layers and services are pinned as `DIVERGENCE` in those tests: they are facts to
decide on, not corrections made by the vectors. Not covered: the 429/503 of `/v1/mcp-tokens/verify`, the
`Busy` 503 of the lookup gate, `rest_auth` caches expiring in time (the vectors clear them), the audit rows.
