# Architecture and the brain-assist request lifecycle

The component diagrams are in [Architecture](../ARCHITECTURE.md); two short explainers are
[memory through MCP](../how-it-works/memory-via-mcp.md) and [the full stack](../how-it-works/full-stack.md).
This page explains how the parts talk to each other, and then follows one chat
turn through `brain-assist`.

## The layers

```
clients        browser            apps / CLI / desktop shell          MCP clients
                   │ 8769 LAN / 8770 OIDC       │ sbmcp_ device token        │ sbmcp_ / OAuth
edge           nginx (dashboard role) ─────────┼────────────────────────────┤
                   │ /api  /rag  /assist        │                            │
core           eri-brain-api ◄── eri-mcp (8767 brain, 8768 coding)   brain-assist ──► any OpenAI-compatible endpoint
(eri-core or       │  ▲                                                  │  ├─► eri-brain-api /v1/ask, memories, users, token verify
 4 containers)     │  └── eri-brain-ingest (connectors, nightly)          │  ├─► built-in tools (HA, CalDAV, mail, web…)
               eri-rag-api ── reranker (optional)                        │  └─► add-ons: finance/health/chef-agent, any MCP/OpenAPI
storage        PostgreSQL + pgvector (one DB), named volumes             └── SQLite stores in /data (agents, history, schedules…)
```

- **eri-brain-api** owns people, tokens, scopes, connector credentials and the
  memory and journal layers. `/v1/ask` fans out to the four layers: memories,
  documents (via eri-rag-api), coding sessions and journal.
- **eri-brain-ingest** (a nightly cycle) reads each person's connector credentials from eri-brain-api
  (`/v1/internal/connections/{service}`, service token) and imports documents.
  Each document is owned by the credential holder, or by a routing rule for
  shared connectors.
- **eri-rag-api** handles chunking, embedding, hybrid search, Reciprocal
  Rank Fusion and cross-encoder reranking.
- **brain-assist** is the assistant: it handles text, voice and WebSocket
  turns, tools, agents, approvals, conversation history, tasks, schedules and
  the ERI Code API. It talks to eri-brain-api over REST with a service token, and
  never over MCP.
- **Tool servers** (`chef-agent`, `finance-agent`, `health-agent`, or yours)
  are plain HTTP services described by OpenAPI. brain-assist turns each
  operation into a tool and signs the caller's identity on every call.
- **Android apps** talk only to brain-assist (`/v1/assist`, `/v1/assist/ws`,
  `/v1/app/*`, `/v1/history`…). The contract is
  [SPEC §1](../brain-assist/SPEC.md).

## Who is calling: identity at each hop

| Hop | How the caller is known | Code |
|---|---|---|
| Browser → dashboard nginx | Port 8769 has no identity (LAN/admin). On port 8770, oauth2-proxy has authenticated the user and nginx forwards `X-Forwarded-Email`. Incoming identity headers are always overwritten. | `eri-brain-dashboard/nginx.conf`, `docs/deploy/reverse-proxy.md`, `docs/deploy/oidc.md` |
| → eri-brain-api, eri-rag-api | `brain_core.auth.ActorResolver`: OIDC header (only with `BRAIN_TRUST_IDENTITY_HEADER=1`), then admin token, then `sbmcp_` MCP token, then service token | `packages/brain_core/auth/`, `shared/rest_auth.py` |
| → brain-assist | Either a `Bearer sbmcp_…` token (its SHA-256 is verified by eri-brain-api), or the web proxy: `X-Brain-Proxy-Secret` (`ASSIST_PROXY_SECRET`) plus the e-mail. The result is a `Principal`. | `brain-assist/assist/auth.py` |
| brain-assist → tool server | `X-Brain-Identity`: an Ed25519 JWS signed by brain-assist, with the JWKS at `/v1/broker/jwks`. `X-Brain-Connectors` carries the caller's own credentials, only if the server declares them and the operator trusts it. | `brain-assist/assist/mcp_client/broker.py`, `packages/brain_core/broker.py`, SPEC §32 |

Data visibility is a separate question from identity. It is answered by
**scopes** (`packages/brain_core/scopes/`, SPEC §31): isolation is the default,
and grants are explicit (`member` of a shared scope such as a household, or
`reader` of another account). Grants are not transitive.

## One chat turn through brain-assist

The entry points are in `brain-assist/assist/main.py`:

- `POST /v1/assist`: JSON, or multipart with audio, images or files.
- `WS /v1/assist/ws`: streaming text and voice, with cancel (barge-in) and
  `action_result`. Implemented in `assist/voice/ws.py`.
- `POST /v1/chat/completions`: OpenAI-compatible SSE. Accepts optional
  `reasoning_effort` and `thinking` fields (SPEC §37.3.2). Implemented in
  `assist/openai_compat.py`.

The web chat reaches these through the dashboard's `/assist/` location, which
is an explicit **allowlist regex** in `eri-brain-dashboard/nginx.conf`. A new
endpoint that the browser must call has to be added there as well.

What happens in a turn (`assist/orchestrator.py`, `start_turn`, then `_run`):

1. **Authenticate.** `auth.require_principal` returns a `Principal` (`user_id`,
   `scopes`, `writable`…). Code that touches a person's data calls
   `principal.ensure(uid)`.
2. **Pick the tools.** `router.route()` runs. It
   offers every built-in tool in `tools.CANONICAL` that is
   registered.
   - `tools.visible()` removes `owner_only`/`allow`-filtered tools.
   - Chat clients also get `artifact`, `ask_user` and `timer`.
   - MCP/OpenAPI tools are appended **last**, in a stable order, so the
     prompt prefix stays cached.
   - A custom agent does **not** change the offered block. Its allowlist is
     enforced when a tool is executed (`AgentTurn.allows`), and the model is
     told which tools it may use.
3. **Prefetch.** For personal questions, memories are fetched on a fast lane
   with a short timeout, and a speculative `/v1/ask` starts early.
4. **LLM step.** `llm.chat` / `llm.chat_stream` call
   `{LITELLM_BASE}/chat/completions` (`ASSIST_MODEL`, `ASSIST_MODEL_DEEP`).
   Streamed reasoning goes to the reasoning block (SPEC §37).
5. **Run tools.** Tools that the agent does not allow, or that were not
   offered, are refused (`_refuse`).
   - The others run in parallel (`_exec_tool`) with a timeout:
     `ServerTool.timeout_s`, or `TOOL_TIMEOUT_S` (8 s).
   - Exceptions become text for the model.
   - Every call is logged as one line by `assist/toollog.py`, with secrets
     dropped.
   - The loop runs for at most `MAX_STEPS` steps.
6. **Device tools** (phone actions such as `set_timer`) suspend the turn. The
   app executes the action and sends `action_result`, then `resume_turn`
   continues.
7. **Writes** never run unattended (see
   [security.md](security.md#5-write-operations-and-approvals)). Built-in
   writes return a draft and a `confirm_id`. External write tools create a
   phone approval (`assist/approvals.py`).
8. **Persist.** The turn is written to the conversation history (SPEC §16),
   then the citations (§37), the context budget and condensation (§34), and
   the end-of-conversation memory (`assist/memory_end.py`, which excludes
   health tools).

## State and storage

- PostgreSQL holds memories, documents, people, tokens, scopes and connector
  credentials. Connector credentials are encrypted at rest (AES-256-GCM,
  `CONNECTOR_KEY_FILE`).
- brain-assist keeps its own SQLite files under `/data`: agents, MCP servers,
  history, schedules and others. Its sessions live in process memory, which is
  why it runs with **one uvicorn worker**.
- Schema changes go in `packages/brain_core/db/migrations/` (versioned, tracked
  in `schema_migrations`).

## Where to read more

- [SPEC.md](../brain-assist/SPEC.md):
  - §1 server API, §16 history, §17 agents, §19 MCP/OpenAPI servers;
  - §31 scopes, §32 credential broker, §34 context, §36 tasks, §37 citations.
- [docs/deploy/oidc.md](../deploy/oidc.md) and
  [docs/deploy/reverse-proxy.md](../deploy/reverse-proxy.md): how OIDC is rolled
  out, and why each port means what it means.
- [ADR 0001](../adr/0001-eri-task-backbone.md): an example of how a large
  decision is recorded.
