# Memory profile: ERI Brain without the assistant

The memory layer on its own: memories, journal, hybrid document search, the dashboard, and the **MCP endpoint** your AI clients plug into (Claude Code, Cursor, Hermes, Open WebUI, any MCP client). No chat, agents, tasks or voice. It is the same ERI Brain, not a different product: it is how you keep the tools you already use and add a persistent, multi-user memory to them.

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
./install.sh --profile memory                      # postgres, API, search, dashboard, MCP
./install.sh --profile memory --with-documents     # + the ingest container (connectors, a folder of notes)
./install.sh --profile memory --with-coding-mcp    # + the Coding MCP (code graph, coding sessions) on :8768
```

It asks for the model endpoint like the other profiles (chat model, fast model, embeddings; no "reasoning model": that one belongs to the assistant) and nothing else. `-y` never asks.

## What runs

| Service | Why |
|---|---|
| `postgres` | memories, vectors, full text, the registry |
| `eri-brain-api` | memories, journal, `/v1/ask`, users and tokens |
| `eri-rag-api` | document search (hybrid vectors + full text, optional reranker) |
| `eri-brain-dashboard` | the web UI; in this profile it shows only what exists without the assistant |
| `eri-mcp` | the MCP endpoint, `:8767/mcp` (and `:8768/mcp` with `--with-coding-mcp`) |
| `eri-brain-ingest` | **only with `--with-documents`** (the `documents` profile). The connectors and the folder of notes that FILL the document store. A separate container on purpose: it parses untrusted files with LibreOffice and ffmpeg |

Not started: `brain-assist` (and with it chat, agents, tasks, voice, the phone apps' assistant). Five containers (six with `--with-documents`; `--with-coding-mcp` adds none: the Coding MCP is a listener of `eri-mcp`), against seven for `essential`.

## How it is wired

The installer writes three lines to `.env`, so a re-run (`./install.sh` is how a change is applied) and every later `docker compose` command see the same stack:

```
ERI_PROFILE=memory
COMPOSE_FILE=docker-compose.yml:docker-compose.memory.yml
ERI_MODULES=memory
```

`docker-compose.memory.yml` moves `brain-assist` to the profile `assist` and `eri-brain-ingest` to the profile `documents`. `ERI_MODULES` is the one switch every reader asks ([`GET /v1/capabilities`](../operate/modular-core.md)): the API (erase and export skip the assistant's stores, the status pill does not list it), the dashboard (tabs and settings cards of absent modules disappear) and the MCP tool list. Name a module to switch it on: `ERI_MODULES=memory,crm` once `MONICA_URL` points at your Monica.

Portainer, the Unraid compose manager and other UIs that ignore `.env`'s `COMPOSE_FILE` must name both files explicitly.

## Connect an AI client

1. Open the dashboard (`http://localhost:8769`), *Settings → Memory, access & spaces → MCP tokens*, create a token (shown once; one per client, scoped to a person).
2. Add the server:
   ```bash
   claude mcp add --transport http eri-brain http://localhost:8767/mcp --header "Authorization: Bearer <token>"
   ```
   or, for a client that reads a JSON file (`.mcp.json`, Cursor, Pi):
   ```json
   {"mcpServers": {"eri-brain": {"type": "http", "url": "http://localhost:8767/mcp",
                                  "headers": {"Authorization": "Bearer <token>"}}}}
   ```
3. Ask the client to call `how_this_brain_works`, then `search_memories`.

The installer proves the endpoint before it says it is done: a handshake and the tool list with the service token (after REST auth is enforced), and it prints the URLs.

**Tools in this profile.** Of the Brain MCP's 31 tools, the 16 that need something this profile does not run are not advertised: tasks (4, they go through brain-assist), CRM (5, Monica), wiki and notes (3), the map (2) and the project registry (2). Memories, journal, documents, search, `ask_brain` stay. With `--with-coding-mcp` the ticket tools (they go through brain-assist) are left out of the Coding MCP too. `add_journal_audio` needs a speech-to-text endpoint of yours (`STT_BASE`), and `how_this_brain_works` still describes every layer: read it as the full product's guide.

**Several people.** Per-person scopes and per-person MCP tokens work as in every profile. A per-person *dashboard* sign-in needs an identity provider (`--profile auth`, [OIDC](../deploy/oidc.md)); without it, whoever reaches the dashboard port acts as the primary person, so keep it on loopback or behind your own proxy.

## What degrades, honestly

- The Settings → Models and background-job pages live in the assistant: choose models in `.env` (`LLM_MODEL`, `LLM_MODEL_FAST`).
- Tasks, calendar views, chat, voice, mail, finance and the other assistant modules are absent. The `search`, `calendar` and `convert` profiles belong to the assistant and are refused with `--profile memory`.
- The REST API is bound to `127.0.0.1:8050`. Hermes or another host needs a reverse proxy or a `docker-compose.override.yml` ([`integrations/hermes`](../../integrations/hermes/README.md)).
- The phone apps assume the assistant; a memory-only server is not their target.

## Going back and forth

- Add the assistant later: `./install.sh --profile essential` (it generates the assistant's secrets, removes the overlay and `ERI_MODULES=memory` from `.env`, starts `brain-assist`).
- From an existing `essential` install to memory: `./install.sh --profile memory`, then stop the old container with `docker compose stop brain-assist` (the overlay hides it from compose, it does not stop it).
- Add documents later: `./install.sh --with-documents`.

This is an install-time choice about which services run. It is not the Team edition (a separate product, ROADMAP 2026-12-03).
