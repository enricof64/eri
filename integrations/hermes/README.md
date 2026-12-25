# integrations/hermes — ERI as a memory layer for Hermes (optional add-on)

A native **memory provider** plugin for
[Hermes Agent](https://github.com/NousResearch/hermes-agent): plug your Second
Brain into Hermes so every conversation starts with what the brain knows about
the person talking, each question is answered with relevant memories and
documents, and durable facts from the conversation flow back into the brain.

It is an add-on, not a service: nothing in ERI depends on it, the
compose file does not start it, and it does nothing until you install it into a
Hermes instance and configure it.

It is **not** ERI's default assistant. ERI's harness is `brain-assist` (app,
voice, WhatsApp, OpenAI-compatible API, scheduled jobs, end-of-conversation
memory): it already does what this plugin does, without Hermes. Use this
integration only if you run Hermes and want it to read and write your Second
Brain. Its tests stay in CI (`.github/workflows/tests.yml`) so it keeps working.

The end-to-end walk-through (memory-profile install, network, token, plugin, scope map, verification, privacy) is
[Hermes as a memory layer](../../docs/install/hermes-memory-layer.md); this file is the reference for the plugin.

Proactive notifications: scripts and jobs post to the push webhook configured
by `ERI_PUSH_URL` / `ERI_PUSH_SECRET` (legacy names `HERMES_PUSH_URL` /
`HERMES_PUSH_SECRET` still read). By default that is brain-assist's
`/v1/internal/push/<route>`; it accepts the same body and HMAC signature as
Hermes's push webhook, so a Hermes install can be pointed at either.

## What it does

| Hermes hook | What happens |
|---|---|
| `initialize` | maps the platform identity (WhatsApp/Telegram id, chat id, `platform:<name>`) to brain scopes — fail-closed; computes the session block and drains the spool in the background |
| `system_prompt_block` | injects the agent's *soul* (optional), the persona of the person talking and — only if explicitly granted — their last known location |
| `queue_prefetch` / `prefetch` | unified retrieval from `POST /v1/ask` (memories, journal, documents, tasks, calendar…), prepared off the hot path |
| `on_pre_compress` | distils durable facts **before** Hermes drops context, and hands them to the compressor |
| `on_session_end` | spools the conversation and returns at once; a daemon thread distils facts (`POST /v1/memories/`, with `fact_key` so a new value supersedes the old one) and archives the log (`POST /v1/sessions/`, `session_type: hermes_chat`) |
| `on_delegation` | records the result of a sub-agent task |

Writes happen only for a known identity in the `primary` agent context (never
from cron, sub-agents or flushes), and only into that identity's `write_user`.
Everything written carries `source_ui: hermes`.

## Install

1. **Copy the plugin** into the Hermes home (the user plugin directory):

   ```bash
   HERMES_HOME=/path/to/hermes-home ./sync.sh --deploy
   # or by hand: cp -r second-brain "$HERMES_HOME/plugins/second-brain"
   ```

   In the Hermes Docker image `HERMES_HOME` is the mounted data directory
   (`/opt/data` inside the container); copy into its host side. No image
   rebuild: Hermes discovers `$HERMES_HOME/plugins/<name>/` by itself. The only
   dependency is `requests`, already present in Hermes.

2. **Pick it as the memory provider** in Hermes's `config.yaml`:

   ```yaml
   memory:
     provider: second-brain
   ```

3. **Configure it** in `$HERMES_HOME/.env` (see below) and restart Hermes.
   `./sync.sh` without arguments later tells you whether the installed copy
   still matches the repository.

## Configuration

Read from the process environment first, then from `$HERMES_HOME/.env` (Hermes
does not export its `.env` to plugins, so the plugin reads the file itself).

| Variable | Required | Meaning |
|---|---|---|
| `SECOND_BRAIN_URL` | yes | base URL of `eri-brain-api`, e.g. `http://eri-brain-api:8050` |
| `SECOND_BRAIN_TOKEN` | yes | an ERI token (see below) |
| `SECOND_BRAIN_SCOPE_MAP` | yes, to do anything | JSON: platform identity → scopes (see below). Empty = nobody is recognised, nothing personal is read or written |
| `SECOND_BRAIN_SOUL_SCOPE` | no | scope holding the agent's own memories with `category: soul` (e.g. `alice-agents`). Empty = no soul section |
| `SECOND_BRAIN_LLM_URL`, `SECOND_BRAIN_LLM_MODEL` | no | OpenAI-compatible endpoint (`…/v1`) and model for fact distillation. Unset = no distillation (the conversation log is still archived) |
| `SECOND_BRAIN_LLM_API_KEY` | no | bearer key for that endpoint |
| `SECOND_BRAIN_LLM_MAX_TOKENS` | no | default 3072 (reasoning models spend budget before answering) |
| `SECOND_BRAIN_DATA_DIR` | no | where the spool lives; default `$HERMES_HOME/second-brain` |
| `SECOND_BRAIN_TRACE` | no | `1` writes a lifecycle trace (contains platform and chat ids) to the data dir |
| `SECOND_BRAIN_PREFETCH_WAIT`, `SECOND_BRAIN_BLOCK_WAIT`, `SECOND_BRAIN_LOCATION_TIMEOUT` | no | waits in seconds (defaults 5, 2, 2.5) |

**Scope map.** Keys are a chat id, a sender id, or `platform:<name>` for
platforms without a sender (checked in that order, so a group chat never
inherits its sender's personal scope):

```json
{
  "<your-dm-id>":      {"read_users": ["alice", "family"], "write_user": "alice", "location_user": "alice"},
  "<family-group-id>": {"read_users": ["family"], "write_user": null},
  "platform:api_server": {"read_users": ["alice", "family"], "write_user": null}
}
```

`write_user: null` reads without writing. `location_user` is opt-in per
identity and must be one of its `read_users`; without it no location is ever
shown (the location layer needs a Dawarich token for that person in the brain).

**Token and scopes.** The plugin calls `GET/POST /v1/memories/`, `POST /v1/ask`,
`GET /v1/location/current` and `POST /v1/sessions/`; every scope named in the
map (and the soul scope) must be inside the token's scope, or eri-brain-api answers
403. Use a personal token, not the service `BRAIN_REST_TOKEN`. Two ways to get one: the dashboard (*Settings → Memory,
access & spaces → MCP tokens*, scope *me and my groups*) or the REST call below
([step 3 of the walk-through](../../docs/install/hermes-memory-layer.md#3-create-a-personal-token)):

```bash
# as the person whose memories Hermes should use (dashboard session or token)
curl -X POST "$SECOND_BRAIN_URL/v1/mcp-tokens/" -H 'Content-Type: application/json' \
     -d '{"name": "hermes", "user_scope": "@me"}'
```

`@me` is you plus your shared groups; to add a soul scope list scopes
explicitly (`"user_scope": "alice+family+alice-agents"` — you may name agent
scopes you own). A token from «Collega un agente» is bound to one agent scope:
use it only if Hermes should see nothing but that scope (then map identities to
it). An administrator token scoped to `all` works but gives Hermes every
person's data — avoid it.

**Network.** `eri-brain-api` must be reachable from Hermes but not from the
internet (see [`docs/deploy/reverse-proxy.md`](../../docs/deploy/reverse-proxy.md)):
attach Hermes to ERI's Docker network and use
`http://eri-brain-api:8050`, or add a mapping of port 8050 on a private interface (LAN/VPN). In the memory profile
the API is published on `127.0.0.1:8050` only (`docker-compose.core.yml`), so another host needs one of those; examples in
[the walk-through](../../docs/install/hermes-memory-layer.md#2-let-hermes-reach-the-rest-api).
The public `/api` path is behind the OIDC login and does not accept the plugin.

## Data kept locally

The spool (`spool.jsonl`) holds **raw conversations** waiting to be distilled,
until the brain accepts them; the optional `trace.log` holds platform ids. Both
live in `SECOND_BRAIN_DATA_DIR`, outside the plugin directory, so a plugin
installed as a symlink to this repository never puts them in a `git add`.

## Tests

```bash
cd integrations/hermes && python -m pytest tests -q
```

Standard library and `pytest` only: the HTTP client and the LLM are doubles,
and `tests/conftest.py` loads the plugin from this directory, not from an
installed copy.
