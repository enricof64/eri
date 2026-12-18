# The full stack, end to end

Core, assistant, add-ons and apps, following one message from a phone and then the things that happen without one.

> **Last verified against** `main` at `eec48c33e` (2026-12-18). Map and tables: [Architecture](../ARCHITECTURE.md).
> Memory only: [memory through MCP](memory-via-mcp.md).

```mermaid
flowchart TB
    APP["Apps: ERI Chat, ERI Brain, Note, Task<br/>desktop shell, eri CLI, browser"]
    PROXY["your reverse proxy (TLS)"]
    subgraph assistant["Assistant"]
        BA["brain-assist 8790<br/>history in SQLite /data"]
    end
    subgraph core["Core"]
        DASH["dashboard 8769 / 8770"]
        API["eri-brain-api 8050"]
        RAG["eri-rag-api 8771"]
        DB[("postgres")]
        ING["eri-brain-ingest"]
    end
    subgraph addons["Add-ons"]
        AG["finance / health / chef agent"]
    end
    EXT["Wealthfolio, Open Wearables, Mealie,<br/>banks, your connectors' services"]
    LLM["model endpoint"]
    PUSH["ntfy / APNs"]
    APP --> PROXY
    PROXY -- "app token" --> BA
    PROXY -- "web" --> DASH
    DASH -- "/assist, proxy secret" --> BA
    BA -- "REST" --> API & RAG
    API & RAG --> DB
    BA -- "signed identity" --> AG
    AG --> EXT
    BA --> LLM
    BA --> PUSH
    ING --> EXT
    ING --> API & RAG
```

## A message, step by step

1. **Pairing, once.** In the dashboard you open the pairing page, which shows a QR with a one-time code (5 minutes, single use). The app sends it to `POST /v1/app/pair` on brain-assist and receives its **device token** (`sbmcp_...`, up to 365 days). Alternatively the app signs in with your identity provider and swaps the `id_token` at `POST /v1/auth/exchange`. ERI Brain can hand its profile to the other ERI apps; each app also works alone.
2. The app sends the message to brain-assist over your proxy (REST, WebSocket for voice and streaming, or SSE) with `Authorization: Bearer <device token>`. The browser instead goes through the dashboard nginx, which adds the verified e-mail and a shared secret.
3. brain-assist asks `eri-brain-api` who the token belongs to (it sends only the SHA-256; the answer is cached 60 s) and builds a `Principal` with that person's scopes.
4. It picks the tools this person may use (built-in tools, plus the tools of registered add-ons and MCP servers) and, for personal questions, prefetches memories and documents through REST (`/v1/ask`, search) with the service token.
5. It calls your model endpoint with the prompt and the allowed tools, and loops: model, tools in parallel, model again, up to a step limit.
6. A tool of an **add-on** (say Finance) is an HTTP call from brain-assist to the add-on carrying a short-lived **signed identity** (`X-Brain-Identity`), and the person's own connector credentials only if the operator trusts that server. The add-on uses its own credentials to reach Wealthfolio or a bank provider and fails closed without the signature.
7. A **write** never runs unattended: built-in writes return a draft to confirm; external writes create an approval card on the phone (delivered by push) and wait. Device actions (a timer) pause the turn until the app answers.
8. The turn is stored in the conversation history (SQLite under `/data`), citations are attached, and the answer streams back.
9. Push goes through `notify()`: UnifiedPush (ntfy is the reference) on Android, APNs on iPhone when configured.

## What happens without a message

- **Ingest:** a nightly cycle in `eri-brain-ingest` reads each person's connectors (Nextcloud, Paperless, CalDAV, Immich, a folder...) and writes chunks to the document store.
- **Proactive agents and Crews:** brain-assist reacts to mail, events and webhooks; they start in shadow mode and anything that writes waits for approval.
- **Host cron jobs:** briefings and news call `POST /v1/internal/jobs/{name}` with `INTERNAL_TOKEN` (the same value the API and ingest know as `ASSIST_INTERNAL_TOKEN`).
- **Modules:** `GET /v1/capabilities` tells the dashboard which tabs exist, from `ERI_MODULES`, saved admin toggles and the manifests add-ons serve at `/.well-known/eri-addon.json`.

## Which secrets exist

| Secret | Used by |
|---|---|
| device token | a phone, the desktop shell or the CLI to brain-assist |
| MCP token | an outside AI client to `eri-mcp` |
| `BRAIN_REST_TOKEN` | containers calling the API and search |
| `BRAIN_ADMIN_TOKEN` | the operator on the registry |
| `ASSIST_INTERNAL_TOKEN` / `INTERNAL_TOKEN` | the API, ingest and cron calling brain-assist |
| `ASSIST_PROXY_SECRET`, `BRAIN_PROXY_SECRET` | the dashboard nginx, so the e-mail header is believed |
| `ERI_ADDON_<ID>_TOKEN` | brain-assist and the API calling an add-on |
| `CONNECTOR_KEY_FILE` | decrypts stored connector credentials (back it up) |

## What you do not need

You can skip every add-on (Finance, Health and Chef are experimental), the ERI Code overlay, WhatsApp, the
browser agent, the attachment sandbox, the extra apps (Note, Task, Message, Phone) and the desktop shell. The
minimum for a working assistant is `--profile essential`: postgres, the core, brain-assist, ingest and one model endpoint.
