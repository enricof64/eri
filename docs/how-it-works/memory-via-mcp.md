# The memory layer through MCP (no assistant)

You already use Claude Code, Cursor, Open WebUI or another MCP client, and you want a persistent, multi-person
memory behind it. This page is what happens when only the **core** runs and an outside client calls it.

> **Last verified against** `main` at `eec48c33e` (2026-12-18). Detail: [modular install](../operate/modular-core.md),
> [memory profile](../install/memory-profile.md), [authentication](../guide/authentication.md). Whole map: [Architecture](../ARCHITECTURE.md).

```mermaid
flowchart LR
    C["MCP client<br/>Claude Code, Cursor, ..."]
    subgraph core["eri-core (one container)"]
        M["mcp role<br/>8767 memory, 8768 coding"]
        A["api role<br/>eri-brain-api 8050"]
        R["rag role<br/>eri-rag-api 8771"]
        D["dashboard role<br/>8769"]
    end
    DB[("postgres<br/>pgvector")]
    LLM["your OpenAI-compatible endpoint<br/>embeddings and chat"]
    I["eri-brain-ingest<br/>optional"]
    C -- "MCP, Bearer sbmcp_ token" --> M
    M -- "REST, service token" --> A
    A --> R
    A & R --> DB
    A & R -.-> LLM
    I --> A & R
    D --> A
```

## What runs

- `postgres` and `eri-core` (roles `api`, `rag`, `dashboard`, `mcp`): **2 containers** on a new
  `./install.sh --profile memory` install (3 with `--with-documents`, which adds `eri-brain-ingest`). The older
  split topology is 5 containers (6 with documents): `eri-brain-api`, `eri-rag-api`, `eri-brain-dashboard`, `eri-mcp`.
- The Coding MCP (`:8768`) only with `--with-coding-mcp`. The reranker is optional (`--with-rerank`).
- `ERI_MODULES=memory` hides the tools that need the assistant or an add-on (16 of the 31 Brain MCP tools: tasks, CRM, wiki and notes, map, project registry).

## A typical request

1. **Once:** in the dashboard (`:8769`), Settings, MCP tokens, create a token for one person. It is shown **once**; only its SHA-256 is stored.
2. **Once:** add the server to the client: `http://<host>:8767/mcp` with the header `Authorization: Bearer <token>`.
3. The client opens a streamable-HTTP MCP session and lists the tools. It should call `how_this_brain_works`, then `search_memories`.
4. `eri-mcp` hashes the token and asks `eri-brain-api` (`POST /v1/mcp-tokens/verify`) who it is and which scopes it may read. An unknown or revoked token is refused; if the API cannot answer, the answer is a failure (503), never a pass.
5. The tool call becomes a REST call to `eri-brain-api` (or `eri-rag-api` for documents) using the internal service token, **clamped to that person's scopes** (their own data plus any shared `family`-type scope they belong to). An MCP token never makes the caller an administrator.
6. Memory search is a vector search in Postgres; `search_documents` and `ask_brain` run hybrid search (pgvector cosine plus full text, merged with RRF, optional rerank). The query is embedded by **your** model endpoint (`EMBED_BASE_URL` or `LLM_BASE_URL`; 1024 dimensions).
7. A write (`add_memory`, `add_journal_entry`) goes the same way into Postgres, tagged with `source_ui` (which client wrote it).
8. Documents get into the store through `eri-brain-ingest` (connectors, or a plain folder of notes) on a nightly cycle, or through your own client.
9. The answer travels back over the same MCP session.

## Where data lives

Everything that matters is in PostgreSQL: memories, journal, chunks and embeddings, users, tokens, scopes and
the connector credentials (encrypted with the key file `CONNECTOR_KEY_FILE`, which belongs in your backup).
Ingested documents are also mirrored as Markdown files. Back up both ([backup and restore](../deploy/backup-restore.md)).

## How auth works here

| Door | Credential |
|---|---|
| MCP `:8767` / `:8768` | per-person `sbmcp_` bearer token, default 90 days |
| MCP OAuth `:8777` / `:8778` (remote web connectors) | OIDC login (Pocket ID, Keycloak, any provider); needs `OIDC_ISSUER`, `OIDC_CLIENT_ID` and a public URL; run it in its own container (`--separate-mcp`) behind a TLS proxy |
| Dashboard `:8769` | LAN port: no per-person identity, keep it on loopback; with the `auth` profile (OIDC) people sign in on the hidden identity port |
| Inside the stack | service token `BRAIN_REST_TOKEN`; administrators use `BRAIN_ADMIN_TOKEN` |

## What you do not need

No `brain-assist`, no phone apps, no chat model with tools, no GPU, no LiteLLM, no OIDC provider (unless you
want remote OAuth connectors or per-person dashboard sign-in), no reranker. You do need an OpenAI-compatible
endpoint for embeddings (and a chat model for fact extraction). Add the assistant later with
`./install.sh --profile essential`.
