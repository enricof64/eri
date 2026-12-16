# Agent memory: ownership, access grants, agentmemory gateway

> **Retired 2026-12-01 (SPEC §810):** agentmemory and its gateway are gone from this repository; coding sessions are captured natively by `eri-capture`. Kept for history.

Coding and home agents (Claude Code, Pi, Hermes, an agentmemory client…)
write memories. Those memories **belong to the person who runs the agents**.
This page explains the model, how a new person connects their own agents, and
how to deploy it.

## The model

The user registry (`brain_users`) has three kinds of scope:

| kind     | what it is                       | who reads it                       | who writes it                  |
|----------|----------------------------------|------------------------------------|--------------------------------|
| `human`  | a person's own memories          | the person, reader grants, admins  | the person, admins             |
| `shared` | a group (e.g. a household)       | its members, reader grants, admins | its members, admins            |
| `agent`  | memories written by agents       | its **owner**, reader grants, admins | its **owner**, its agent tokens, admins |

An agent scope has an `owner_id` (migration
`packages/brain_core/db/migrations/0005_agent_owner.sql`). The rules live in
one place, `packages/brain_core/scopes/ownership.py`, and every service uses
them:

* the owner always reads **and writes** their agent scopes — no grant needed;
* anybody else needs a `reader` grant from an administrator; **a reader grant
  reads and never writes** (eri-brain-api answers `403 scope.read_only`), and it
  never opens the grantor's live services (CRM, calendar, finance, health,
  location: `403 scope.services_not_shared`);
* an agent scope reads and writes only itself: it is not a member of groups
  and does not see its owner's personal memories;
* a token minted for an agent is bound to **one** agent scope of its owner
  (created on first use, default `<owner>-agents`), never `all`.

Administrators read everything by role (they can rewrite the registry
anyway); the page says so instead of pretending otherwise.

## «Accessi alle memorie» (dashboard)

`Settings group → Accessi alle memorie`, backed by `GET /v1/memory-access`
(`eri-brain-api/memory_access.py`):

* **administrator**: every scope (people, groups, agent scopes with their
  owner), who can read each one, every grant; give/revoke read access, add to a
  group, change the owner of an agent scope;
* **everybody else**: read-only — their own memories and agent scopes, who can
  read them, and what they can read (read/write or read-only).

API (all JSON; admin-only where noted):

| method | path | |
|---|---|---|
| GET | `/v1/memory-access` | overview (admin: all; others: their own) |
| POST | `/v1/memory-access/grants` `{subject, object, mode}` | admin |
| DELETE | `/v1/memory-access/grants?subject=&object=&mode=` | admin |
| POST | `/v1/memory-access/agent-scopes` `{scope_id?, display_name?, owner?}` | own scope; `owner` admin only |
| PATCH | `/v1/memory-access/agent-scopes/{id}` `{owner_id}` | admin |
| GET | `/v1/memory-access/agent-namespaces` | used by the agentmemory gateway |
| GET | `/v1/memory-access/admin-check` | 204 for admins (nginx `auth_request`) |

The older per-user endpoints (`/v1/users/{id}/grants`) keep working.

## Connecting your own agents (e.g. a second person)

1. Sign in to the dashboard with your own account.
2. Open **Accessi alle memorie → Collega un agente**, pick the client
   (claude-code, pi, hermes, agentmemory, other), a device name and the agent
   scope (default `<you>-agents`; type another name to keep agents apart).
3. Copy the token (shown once). It is equivalent to
   `POST /v1/mcp-tokens/ {"name": "...", "agent": "claude-code", "agent_scope": "<you>-agents"}`.
4. Configure the client:
   * **agentmemory hooks / client**: `AGENTMEMORY_URL=http://<server>:3110`
     (the gateway) and `AGENTMEMORY_SECRET=<token>`;
   * **MCP clients** (brain MCP): the same token as `Authorization: Bearer <token>`.

Everything those agents remember lands in your agent scope; you see it, other
people do not unless an administrator grants them read access.

## agentmemory behind the gateway

agentmemory (iii engine) has no users. `agentmemory-gateway/` sits in front:

* every request needs an ERI token; the gateway asks eri-brain-api
  `/v1/memory-access/agent-namespaces` which agent scopes the caller may read
  and write (fail-closed if eri-brain-api is unreachable);
* the namespace is agentmemory's `agentId`: the gateway **forces**
  `agentId=<agent scope>` on every namespaced request (query and body);
  sessions/observations/memories/search/context are filtered by it; writes
  bound to a session or a memory are checked against its owner;
* endpoints agentmemory cannot filter by `agentId` (graph, export, mesh, MCP,
  consolidation…) are open only to administrator/service/legacy `all`
  credentials, which are forwarded unchanged (no namespace = everything);
* pick a namespace explicitly with `X-Brain-Agent-Scope: <scope>` (or
  `?brain_scope=`); reading another person's agent scope needs a reader grant;
* behind the dashboard, nginx forwards the signed-in identity with
  `X-Gateway-Secret`; without the secret an identity header is refused.

The dashboard routes `/api/agentmemory/` to the gateway. The file-based
`/sessions/`, `/graphs/`, `/graphs-global/` cannot be filtered per person and
are now administrator-only (nginx `auth_request` → `/v1/memory-access/admin-check`).

Data written before the gateway has no `agentId`: only administrators see it
(unfiltered view). Nothing is deleted.

## Deploy (in this order)

1. **Images**: eri-brain-api, eri-brain-dashboard, agentmemory-gateway (CI builds them);
   agentmemory itself you build locally ([`docs/agentmemory.md`](../agentmemory.md)).
2. **Secrets** in `.env`: `AGENTMEMORY_GATEWAY_SECRET` (nginx ↔ gateway) and
   `AGENTMEMORY_SECRET` (gateway ↔ agentmemory), each `openssl rand -hex 32`.
3. **agentmemory container**: remove the published port (`3111:3111` — it
   exposes every agent's memory to the LAN), set `AGENTMEMORY_SECRET`, keep it
   on the internal network with the gateway. It is a side dependency you build
   yourself (not a published image): [`docs/agentmemory.md`](../agentmemory.md).
4. **Gateway**: `docker compose --profile agentmemory up -d agentmemory-gateway`;
   bind it where your agents can reach it (`SB_AGENTMEM_BIND`, e.g. a Tailscale
   IP — never a public port-forward).
5. **Schema**: eri-brain-api adds `brain_users.owner_id` at start-up (same DDL as
   migration 0005); or run `python packages/brain_core/db/migrate.py`.
6. **Assign existing agent scopes** to their owner (dry run first):

   ```
   python scripts/migrate-agent-owner.py --agent <agent-scope> --owner <person>
   python scripts/migrate-agent-owner.py --agent <agent-scope> --owner <person> --commit
   ```

   It changes only `kind`/`owner_id`; grants and memories are untouched (it
   lists them, and flags a reader grant of the owner on its own agent as
   redundant).
7. **Re-issue agent tokens** with «Collega un agente» and point the agents at
   the gateway. Legacy `all` tokens keep the unfiltered view until revoked.
8. **Review grants** on «Accessi alle memorie» (e.g. remove a reader grant on
   someone's agent scope that is no longer wanted).

## Smoke tests after deploy

* `curl -s -o /dev/null -w '%{http_code}' http://<server>:3111/agentmemory/sessions`
  → connection refused (port not published).
* gateway without a token → `401`; with a member's agent token →
  only that agent scope's sessions.
* as a member (OIDC): `/api/agentmemory/agentmemory/sessions` → own agents only;
  `/sessions/` → `403`; `/api/v1/memories/?user_id=<someone-else's agent scope>` → `403`.
* reader grant: list → `200`, `POST /api/v1/memories/` to that scope → `403 scope.read_only`;
  revoke on the page → list `403`.
