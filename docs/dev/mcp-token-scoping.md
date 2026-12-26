# Dedicated, least-privilege tokens for the two public MCP servers

Design note and analysis. Companion of [mcp-token-model.md](mcp-token-model.md), [token-verdict.md](token-verdict.md) and
[service-token-narrowing.md](service-token-narrowing.md). The implementation and the runbook follow in the next change
(`docs/operate/mcp-tokens.md`).

## The problem

The Brain MCP (`eri-mcp`, endpoint `brain`, source `eri-brain-mcp/server.py`) and the Coding MCP (`eri-mcp-coding`, endpoint
`coding`, source `eri-coding-mcp/`) are the two servers exposed to the outside (Tailscale, an OAuth front, a reverse proxy).
Each one calls the internal REST APIs with the stack-wide service credential `BRAIN_REST_TOKEN` (the same value that
brain-assist, the dashboard proxy, ingest and the contacts sync hold). That value is the bare-hex service token: scope `all`,
`via == "service-token"`, `service=True`, and it is not limited to the routes an MCP needs. If an exposed MCP process is
compromised, whoever reads its environment holds the key to every REST route that a service may call, including
`/v1/internal/*` (which returns connector credentials in clear) and the admin-adjacent routes a service may reach.

The goal: each MCP gets its own token that can reach only the routes its tools call.

## What is true today (read from the code)

1. The MCP authenticates **its callers** with their own `sbmcp_` tokens (`shared/brain_auth.py`, `POST
   /v1/mcp-tokens/verify`, public) or an OIDC login (`GET /v1/users/by-email/{email}`, with `BRAIN_REST_TOKEN`).
2. For the data it calls eri-brain-api and eri-rag-api with `BRAIN_REST_TOKEN` and names the person in `user_id`. The MCP
   itself clamps the person to the caller's scopes (`effective_user`). Because **one MCP process serves several people**, its
   own credential must stay scope `all`: scope narrowing per person is not possible here (that is stage 3 of
   service-token-narrowing.md).
3. `/v1/work/agent/*` on brain-assist (ticket tools of the Coding MCP) is called with the **caller's own** space-bound
   `sbmcp_` token, not with `BRAIN_REST_TOKEN`: `ASSIST_URL` needs no service credential, and nothing changes there.
4. Out of scope, with their own credentials: Kiwix (`KIWIX_URL`, no credential) and the docs index (`DOCS_INDEX_URL`,
   `DOCS_INDEX_TOKEN`). Neither is a REST route of the Brain.
5. `mcp_tokens.capabilities` cannot carry this: the capability vocabulary applies to **space-bound** tokens only, the minting
   route refuses it on an unbound token, and an Actor that carries capabilities is refused on every route
   `brain_core.auth.capabilities` does not map (CRM, tasks, location, knowledge, `/v1/internal/*`...). Changing that touches
   the verdict, its golden vectors and the Rust `eri-authz` mirror. So the preset is **not** a capability set.

## Every REST call the MCPs make

"Dependency" is what the route enforces today. "Needs service" marks a route that a plain (non-service) `sbmcp_` token would
get a 403 or a different answer on: those decide how the preset has to resolve (see "How the token resolves").

### eri-brain-api (`ERI_BRAIN_API_URL`)

| Route | Method | Called by | Dependency today | Plain `sbmcp_` all-token |
|---|---|---|---|---|
| `/v1/memories/` | GET, POST | brain | actor, scope of `user_id` | yes |
| `/v1/memories/search/` | POST | brain, coding | actor, scopes | yes |
| `/v1/memories/{id}` | GET, PATCH, DELETE | brain | actor, write scope | yes |
| `/v1/ask` | POST | brain | actor, scopes | yes |
| `/v1/graph/entity/{name}` | GET | brain | `require_scope_dep` | yes |
| `/v1/journal/` | GET, POST | brain | actor, scope | yes |
| `/v1/journal/audio` | POST | brain | actor, scope | yes |
| `/v1/location/current`, `/v1/location/points` | GET | brain | `require_service_user` (a personal service) | by the actor's rule; same as today for scope `all` |
| `/v1/projects/` | GET, POST | brain | `require_owner()` | yes (unrestricted) |
| `/v1/knowledge/search`, `/note`, `/append` | POST | brain | `require_owner()` | yes (unrestricted) |
| `/v1/knowledge/project-doc/{slug}` | GET, POST | coding | `require_owner()` | yes (unrestricted) |
| `/v1/tasks/lists`, `/v1/tasks/`, `/v1/tasks/{ref}` | GET, POST, PATCH | brain | `require_writable_user` | yes |
| `/v1/crm/contacts`, `/v1/crm/contacts/{id}` | GET | brain | actor, scope | yes |
| `/v1/crm/activities`, `/v1/crm/notes`, `/v1/crm/reminders` | POST | brain | actor, scope | yes |
| `/v1/sessions/` | GET, POST | coding | actor, scope | yes |
| `/v1/users/?active=true` | GET | brain | full registry only for admin or `via == "service-token"`; otherwise a **scoped** view | **no**: other people's memberships vanish, so the shared-scope merge changes |
| `/v1/users/by-email/{email}` | GET | brain, coding (OIDC login path) | admin or `via == "service-token"` | **no**: 403 |
| `/v1/internal/spaces/{sid}/context` | GET | coding | `require_service` | **no** unless the name is a service name |
| `/v1/internal/spaces/{sid}/projects` | GET | coding | `require_service` | **no** unless the name is a service name |
| `/v1/mcp-tokens/verify` | POST | both (caller verification) | public (no credential) | n/a |

### eri-rag-api (`RAG_API_URL`)

| Route | Method | Called by | Dependency today |
|---|---|---|---|
| `/v1/search` | POST | brain | actor, scopes |
| `/v1/document`, `/v1/document/{id}` | GET | brain | actor, scope |
| `/v1/documents/query` | POST | brain | actor, scopes |
| `/v1/sources` | GET | brain | actor, scope |

### Not a REST call of the Brain

brain-assist `/v1/work/agent/*` (the caller's own token), Kiwix, the docs index: see above.

## Grouped by capability

| Capability | Routes | Brain | Coding |
|---|---|---|---|
| memory read/write | `/v1/memories/*`, `/v1/ask`, `/v1/graph/entity/*`, `/v1/sessions/` | yes | `memories/search`, `sessions` only |
| journal | `/v1/journal/*` | yes | no |
| documents (RAG) | rag-api `/v1/search`, `/v1/document*`, `/v1/documents/query`, `/v1/sources` | yes | no |
| tasks | `/v1/tasks/*` | yes | no |
| CRM | `/v1/crm/*` (listed) | yes | no |
| location | `/v1/location/{current,points}` | yes | no |
| owner knowledge | `/v1/knowledge/{search,note,append}`, `/v1/projects/` | yes | `knowledge/project-doc/*` only |
| work spaces (read) | `/v1/internal/spaces/{sid}/{context,projects}` GET | no | yes |
| identity lookup | `/v1/users/?active=true`, `/v1/users/by-email/*` | yes | `by-email` only |

## The two presets

Both are **scope `all`** (see above), minted by an administrator on the host, 90-day expiry, no idle timeout, `created_by =
system`. Both are deny-by-default: a route is reachable only if it is on the list for that preset (method and path, anchored,
segment-exact).

* `mcp-brain`: every row of the brain column above.
* `mcp-coding`: `/v1/memories/search/` POST, `/v1/sessions/` GET and POST, `/v1/knowledge/project-doc/{slug}` GET and POST,
  `/v1/internal/spaces/{sid}/context` GET, `/v1/internal/spaces/{sid}/projects` GET, `/v1/users/by-email/{email}` GET.
* A single-process `eri-mcp` (`MCP_ENDPOINTS=brain,coding`, no split) reads one variable, so it takes the union
  (`mcp-combined`). Prefer the split (`docker-compose.mcp-split.yml`): then each process holds the smaller set.

### How the token resolves, and why the front door does the narrowing

A plain `sbmcp_` token is a **different kind of principal** than the bare-hex service token: `via == "mcp-token"` instead of
`"service-token"`. The table shows four routes that behave differently or are refused for it. To make the MCPs behave
byte-for-byte as today, a preset token resolves to the **same Actor as the service token** (scope `all`, `via ==
"service-token"`, `service=True`), and the narrowing is done earlier, at the REST front door (`shared/rest_auth.py`, used by
both REST services), with the same mechanism as the read-only token and the capture-only token: a deny-by-default allowlist
of (method, path) per preset, answered with `403`, `X-Error-Code: token.preset`.

Consequences:

* The identity is the same as today, so no MCP tool changes behaviour.
* The preset reaches `/v1/internal/spaces/{sid}/context|projects` **and nothing else** under `/v1/internal/`: the service
  flag does not open the rest, because the front door refuses it first. A test pins this with `/v1/internal/notes/*` and the
  connector-credential routes.
* The verdict (`brain_core.auth.tokens.verdict`), its golden vectors and the Rust mirror are untouched. A preset is
  recognised by the **name** of the row (a reserved name, as `internal-services` and `internal-services-ro` already are), and
  only when the token is unbound and scope `all`.

### Names, slots and rotation

Names are unique, so each preset has two fixed slots: `mcp-brain-a` / `mcp-brain-b`, `mcp-coding-a` / `mcp-coding-b`
(`mcp-combined-a` / `-b`). To rotate: mint the idle slot, put the new value in the MCP's environment, recreate the MCP,
check it, revoke the old slot. There is never a moment without a valid token, and no allowlist or env list needs editing.
The public minting route refuses these names: only the host CLI creates them.

### Lifetime

* 90 days (`ERI_TOKEN_DEFAULT_DAYS` default), rotate at day 75. The existing first-use push is skipped for them (`created_by
  = system`).
* **No idle timeout** (`idle_days` NULL): the model note says idle timeout is off for service tokens, and the Coding MCP can
  sit unused for weeks. Expiry is the control.

## What stays forbidden for a preset token

Everything not on the allowlist, which includes (and tests pin): token minting, listing and revoking
(`/v1/mcp-tokens/` except the public `verify`), `/v1/admin/*` (instance settings, spaces, `erase`, `export/*`),
`/v1/me/export`, `/v1/memory-access/grants` and `/v1/users/{id}/grants`, user create/patch/delete, every
`/v1/users/{id}/google|microsoft/*` connector route, `/v1/internal/*` other than the two space GETs, the settings routes, the
ingest and job routes of eri-rag-api (`/v1/jobs/*`, `DELETE /v1/source/*`), `/v1/capture/*`.

## The honest limit

A stolen preset token still reads and writes **every person's** memories, journal, CRM, tasks, documents and location through
the allowed routes, because the MCP serves several people and clamps them in its own code. What the preset removes: the
administration, the credential and connector routes, erase and export, minting, ingest, and (for the Coding MCP) everything
that is not code-session or work-space reading. Narrowing by person needs stage 3 of service-token-narrowing.md. A leak is
now also **separately revocable and expiring**, and the usage of each MCP is visible in `mcp_tokens.last_used_at`.

## Implemented

* `shared/rest_auth.py`: the preset table (`PRESET_RULES`, `preset_of`, `preset_allows`) and the check after the token lookup
  (403 `token.preset`; a preset learned from an earlier lookup is still held when the lookup fails in `log` mode). The lookup
  also returns the row's `name` (an original column, no new rung in the schema fallback).
* `brain_core.auth.actor`: `MCP_PRESET_NAMES`, and the rule that an unbound, scope-`all`, capability-free token with such a
  name resolves to the service token's Actor. The verdict, the golden vectors and the Rust mirror are untouched.
* `brain_api/preset_tokens.py` and `scripts/eri-admin mint-token | revoke-token | token-status`; the public minting route
  refuses the reserved names.
* Compose: `BRAIN_REST_TOKEN_MCP_BRAIN` / `_CODING` in `docker-compose.mcp-split.yml` and `BRAIN_REST_TOKEN_MCP_COMBINED` in
  `docker-compose.core-mcp.yml`, each falling back to `BRAIN_REST_TOKEN` (unset = unchanged). The base `docker-compose.yml`
  `eri-mcp` is left alone on purpose: the core overlay replaces it with `eri-core` and a test keeps their variables identical,
  and inside `eri-core` the MCP shares the API's process, so a dedicated token there protects nothing.
* Tests: the routes of each tool, a forbidden set per preset, the exactness of the allowlist, cache and `log`-mode behaviour,
  the real app with the real resolver (same answers as the bare service token on the allowed routes, 403 elsewhere), the CLI
  (value once, hash only, slots, 0600), and a drift guard that reads the MCP sources.
* Runbook: [`../operate/mcp-tokens.md`](../operate/mcp-tokens.md).

Not done: the Rust `eri-authz` front-door mirror does not know the presets (it serves none of these routes yet); the vectors
in `shared/authz-golden/` are unchanged on purpose.
