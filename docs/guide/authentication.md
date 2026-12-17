# Authentication, multi-user and AI clients

Moved out of the README: how people sign in, how identity is decided, grants and administrators, and how MCP clients connect. A shorter overview is in [Privacy and security](../privacy-and-security.md).

## Authentication and multi-user

ERI Brain is genuinely multi-tenant, and the mechanism is worth understanding
before you expose anything.

**Login is OIDC**, handled by [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy)
sitting in front of the dashboard. Any provider works — Pocket ID, Authentik,
Keycloak, Auth0 are all fine; the project does not prescribe one. Apps, MCP
clients and agents use **per-person tokens** (`sbmcp_*`) minted in the
dashboard, each carrying the scope it may see; the Android apps can pair with a
QR code.

**Identity is decided by the port the request arrived on.** This is the part
that is not obvious. A proxy proves identity by *setting* headers like
`X-Forwarded-Email` — but those headers are exactly what an attacker would
forge, so no rule that inspects headers can tell an authenticated request from a
direct one. The only thing a client cannot lie about is which socket the request
came in through. So the dashboard listens on two ports: the LAN port never
produces an identity no matter what headers arrive, and a second port — not
published on the host, reachable only by the authenticating proxy — is the only
one where identity headers are believed. Everything else in that header family
is overwritten on the way through. The reasoning, and the nginx behaviours it
depends on, are documented at the top of
[`eri-brain-dashboard/nginx.conf`](../../eri-brain-dashboard/nginx.conf).

**Isolation is the default.** A newly created user sees themselves and nothing
else — they do not even know the others exist. Visibility is extended by
explicit grants, one row each:

- `member` — the user belongs to a shared container (a `family` scope holding
  the mortgage, the house, joint plans). Membership grants access to the
  container, **not** to the other members. Conversations of a shared account
  are stored once and visible to every member.
- `reader` — the user may read another account's data. Granted one person at a
  time.

Neither is transitive. Access to a person's *services* is not a grant at all:
it lives in the services themselves, because every tool and agent acts with the
caller's own account (SPEC §31).

**Administrators** create users and grants, can configure another person's
connected modules — every such action lands in an audit table (SPEC §32.6) —
and see the server's state, including a *System → Updates* view of which
containers are behind (an admin-only snapshot written by a host-side script;
no web-facing container gets the Docker socket). One non-negotiable exception:
other people's email addresses never appear in the "who can I see" listing, not
even for an admin.

**Agent users.** A user can be an AI agent with memories of its own, made
visible to selected people. This is precisely what the `reader` grant exists
for: an agent visible to one person and not to another used to be inexpressible
when visibility was inferred from shared group membership.

> [!CAUTION]
> The LAN port of the dashboard grants **project-administrator privileges** by
> design — it is the emergency access path for when OIDC is down. Do not expose
> that port beyond a trusted network, and do not port-forward it. Anything
> reachable from outside must go through the authenticating proxy.

**The dashboard's Chat tab** talks to the assistant as the signed-in person
without holding any token: nginx forwards `/assist/` with the OIDC e-mail and a
secret shared only with brain-assist (`ASSIST_PROXY_SECRET`), and refuses
cross-site requests. See SPEC §16.7.

The full model, including credential precedence (OIDC identity beats the admin
token, deliberately) is in
[`packages/brain_core/auth/README.md`](../../packages/brain_core/auth/README.md) and
[`packages/brain_core/scopes/README.md`](../../packages/brain_core/scopes/README.md).

---

## Connecting an AI client

Two MCP endpoints, both streamable-HTTP and both authenticated with a bearer
token you create in the dashboard:

| Endpoint | World |
|---|---|
| `http://<host>:8767/mcp` | Personal — memories, journal, documents, contacts, tasks |
| `http://<host>:8768/mcp` | Coding — session journal and code graph |

They work with Claude Code, the Claude desktop and web clients, and any other
MCP client. Remote clients that want OAuth with dynamic client registration use
the OAuth fronts of `eri-mcp` (ports 8777 and 8778, started when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `BRAIN_MCP_PUBLIC_URL` / `CODING_MCP_PUBLIC_URL` are set) instead. A good
client calls `how_this_brain_works` once to learn the conventions,
`search_memories` at the start of a conversation, and `log_coding_session` at
the end of a development session.

Coding sessions of any coding CLI (Claude Code, Codex, Pi, QuERI...) are recorded
by [`integrations/eri-capture`](../../integrations/eri-capture/README.md) with a capture-only token (SPEC §810). Plugins for third-party agent hosts live in
[`integrations/`](../../integrations/README.md).

**Optional add-ons**

| Add-on | What it does |
|---|---|
| [Hermes memory provider](../../integrations/hermes/README.md) | Plugs ERI Brain into [Hermes Agent](https://github.com/NousResearch/hermes-agent) as its native memory: persona and relevant memories in every conversation, durable facts and conversation logs written back, identity→scope mapping fail-closed. Installed into a Hermes instance, never started by the compose. **ERI does not need Hermes**: `brain-assist` is the assistant harness; this add-on is only for people who already run Hermes |

**Optional / side services** — not published as images; you build them from
upstream on your machine, and ERI Brain works without them.

| Service | What it is | Why you would want it | How |
|---|---|---|---|
| [agentmemory](https://github.com/rohitg00/agentmemory) | Persistent memory of the coding agents (Claude Code, Pi, Hermes…): sessions, observations, lessons, context at session start. Runs on the [iii](https://github.com/iii-hq/iii) engine | It is the agents' long-term memory: `agentmemory-gateway` gives each person their own namespace, the dashboard's *AgentMem* tab and ERI Code's lessons read from it | Build it locally from upstream with the compose overlay, env vars and health check in [`docs/agentmemory.md`](../agentmemory.md). Not published because iii is Elastic-2.0 |
