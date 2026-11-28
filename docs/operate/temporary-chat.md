# Temporary chat: what it keeps, what it cannot promise

A temporary chat (Android and iOS, ERI Chat and the Chat tab of ERI Brain; menu ⋮ → «Temporary chat») is a conversation that
is gone when it ends. This page is the inventory behind that sentence: every place a chat could persist, what ERI does
about it, and what it cannot control. Contract: SPEC §713.

Legend: **kept nowhere** = ERI guarantees it and a test proves it; **said, not promised** = outside ERI's control, shown
in the app and here; **off** = the feature is not available in a temporary chat.

## Inside ERI

| Place | In a temporary chat |
|---|---|
| Conversation archive, messages, full-text search, titles | **kept nowhere** (the turn has no conversation) |
| Uploaded files (`attachments`), traces (`meta.trace`), voice metrics, context-usage rows | **kept nowhere** |
| End-of-conversation memory (journal, distilled facts, `memory_episodes`) | **kept nowhere** |
| Notes, tasks, reminders, calendar, mail, files, Second Brain writes, timers, follow-ups, background jobs, server actions | **off** (read-only tools only; refused before the handler) |
| Artifacts, images (`generate_image`, «Generate image»), charts, Office files | **off** |
| Undo log, idempotency keys, suspended turns, approvals | **kept nowhere** (nothing with an effect runs) |
| Push notification at the end of a turn, `conversation_updated`, hand-offs («Resume in chat») | **kept nowhere** (no conversation id; closing the connection cancels the turn) |
| Application log | **kept nowhere** for text: a tool line shows `args="-"`. A traceback of an unexpected error can contain text |
| Paid models (cloud, BYOK), their spend ledger | **off** (the chat would leave the server) |
| Backups, dashboard, scheduled jobs | **kept nowhere** (there is nothing in the stores to copy or read) |
| Session memory | the chat lives in ONE in-memory session, dropped when the socket closes, on `POST /v1/assist/end`, or after `EPHEMERAL_TTL_S` (default 1800 s) idle |

## Outside ERI (said, not promised)

- **LiteLLM** can log requests and responses (its `callbacks`, its database): that is the operator's configuration, not ERI's.
  Check it if the promise matters to you.
- **llama-server / llama-swap** keep a prompt cache in the **host's RAM** (`--cache-ram`), never on disk as far as ERI uses
  it (it never asks for a slot save; checked 2026-11-28 on the reference host: `--slot-save-path` is set, its folder does not
  exist). The text of a chat can stay in that RAM until the model is unloaded or the cache is replaced.
- **Web search, URL reads, GIF search**: the query goes to a third party (SearXNG and the sites it asks). They stay available
  because they are reads; the app says so.
- **The Second Brain's own services** (`mem0-api`, `eri-rag-api`) log the reads the chat triggers (`ask_brain`, prefetch).
- **Reverse proxy** (Caddy, Cloudflare tunnel) and **MCP servers the person connected** keep their own logs.
- **The phone**: copy, share, the system keyboard's dictation and learning, screenshots (blocked on Android while the chat
  is open, not on iOS), the system's own backup (the chat writes no file).

## Settings

`EPHEMERAL_TTL_S` (default 1800, minimum 60): how long an idle temporary session may stay in memory if its socket was never
closed cleanly. There is no switch to turn the feature off on the server: a temporary chat only ever *removes* things.
