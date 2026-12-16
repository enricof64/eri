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
| Notes, reminders, mail, Second Brain writes, timers, follow-ups, background jobs | **off** (read-only tools only; refused before the handler) |
| Calendar events, tasks, smart-home actions, uploads to Paperless / Nextcloud | **allowed only after an explicit «yes»** in the person's NEXT message (a draft held in memory, 10 minutes). Nothing of the chat is kept by ERI, but the effect stays where it was made. **A file uploaded to Paperless or Nextcloud is indexed by the Second Brain's ingest and its content can come back as documents and distilled memories**: do not use it if the chat must leave no trace |
| Files made by the `python` tool | **kept nowhere**: no scratch folder is used (the run gets no scope), the returned files are in-memory artifacts |
| Artifacts, images (`generate_image`, «Generate image»), charts, Office files | **kept in memory only**: an in-memory store (no file), readable by its person while the chat's session lives, `no-store`, deleted with the session |
| Undo log, idempotency keys, suspended turns, approvals | **kept nowhere** (nothing with an effect runs) |
| Push notification at the end of a turn, `conversation_updated`, hand-offs («Resume in chat») | **kept nowhere** (no conversation id; closing the connection cancels the turn) |
| Application log | **kept nowhere** for text: a tool line shows `args="-"`. A traceback of an unexpected error can contain text |
| Paid models (cloud, BYOK) | **allowed, no warning in the app**. The text goes to the provider (see below). The spend ledger records tokens and cost, with no conversation id and no text |
| Backups, dashboard, scheduled jobs | **kept nowhere** (there is nothing in the stores to copy or read) |
| Session memory | the chat lives in ONE in-memory session, dropped by «End» (`end_session`), `POST /v1/assist/end`, or `EPHEMERAL_TTL_S` (default **300 s**) after its socket was last used (a sweeper checks every minute, so an expired session does not wait for another request). A network drop or the app in the background can resume it inside that window |

## Outside ERI (said, not promised)

- **Cloud / BYOK models (risk accepted by the owner)**: with such a model the text of the chat is sent to the provider, which keeps what its terms say. The app does not warn about it.

- **LiteLLM** can log requests and responses (its `callbacks`, its database): that is the operator's configuration, not ERI's.
  Check it if the promise matters to you.
- **llama-server / llama-swap** keep a prompt cache in the **host's RAM** (`--cache-ram`), never on disk as far as ERI uses
  it (it never asks for a slot save; checked 2026-11-28 on the reference host: `--slot-save-path` is set, its folder does not
  exist). The text of a chat can stay in that RAM until the model is unloaded or the cache is replaced.
- **Web search, URL reads, GIF search**: the query goes to a third party (SearXNG and the sites it asks). They stay available
  because they are reads; the app says so.
- **The Second Brain's own services** (`eri-brain-api`, `eri-rag-api`) log the reads the chat triggers (`ask_brain`, prefetch).
- **Reverse proxy** (Caddy, Cloudflare tunnel) and **MCP servers the person connected** keep their own logs.
- **The phone**: copy, share, the system keyboard's dictation and learning, screenshots (not blocked), the system's own backup (the chat writes no file).

## Settings

`EPHEMERAL_TTL_S` (default 300, minimum 30): how long a temporary session stays in memory after its socket was last used (the window to resume after a network drop). There is no switch to turn the feature off on the server: a temporary chat only ever *removes* things.
