# Hermes as a memory layer

You run [Hermes Agent](https://github.com/NousResearch/hermes-agent) and you want ERI only as its memory: no ERI chat,
no ERI agents, no phone apps. This page is the whole path, in order. It uses the [memory profile](memory-profile.md)
(two containers) and the Hermes plugin in [`integrations/hermes`](../../integrations/hermes/README.md), which stays
where it is: it is an external integration, not part of the ERI services.

What you get: every Hermes conversation starts with what the brain knows about the person talking, each question is
answered with relevant memories and documents, and durable facts from the conversation flow back into the brain.
Everything is kept per person, behind the same scopes as every other ERI client.

## 1. Install the memory profile

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
./install.sh --profile memory                    # postgres + eri-core (API, search, dashboard, MCP)
./install.sh --profile memory --with-documents   # optional: also fill the document store from folders and connectors
```

The installer asks for a model endpoint (chat model, fast model, embeddings) and nothing else. What runs and what is
left out: [memory profile](memory-profile.md#what-runs).

## 2. Let Hermes reach the REST API

The plugin talks to the REST API of `eri-brain-api` (`/v1/memories/`, `/v1/ask`, `/v1/sessions/`), not to MCP. In the
memory profile that API is published on **`127.0.0.1:8050`** only, on purpose: it must not sit on the LAN in the clear
([`docker-compose.core.yml`](../../docker-compose.core.yml)). Pick the case that matches where Hermes runs.

**Hermes on the same host, outside Docker.** Nothing to do: `SECOND_BRAIN_URL=http://127.0.0.1:8050`.

**Hermes in a container on the same host.** Join ERI's Docker network, where `eri-brain-api` resolves by name (the
memory profile keeps that name as an alias of the core container). Find the network name first; unless you set
`COMPOSE_PROJECT_NAME` it is `second_brain_default`:

```bash
docker network ls --filter name=_default --format '{{.Name}}'
```

Then, in the compose file that runs Hermes (`hermes` and the volume path are placeholders for your own service):

```yaml
services:
  hermes:
    # ... your existing Hermes service ...
    networks: [default, eri]
    environment:
      SECOND_BRAIN_URL: http://eri-brain-api:8050

networks:
  eri:
    external: true
    name: second_brain_default
```

No port is opened and nothing is exposed to the LAN. The URL in `SECOND_BRAIN_URL` is the same one used in step 5.

**Hermes on another host.** Two ways, both private:

- Publish the port on one private interface (a VPN or LAN address you own) with an extra mapping. In ERI's checkout,
  create or extend `docker-compose.override.yml`; `./install.sh` adds it to `COMPOSE_FILE` by itself
  ([`install.sh`](../../install.sh)), and a plain `docker compose up -d` after that applies it:

  ```yaml
  services:
    eri-core:
      ports:
        - "192.0.2.10:8050:8050"      # example VPN address of the ERI host; the 127.0.0.1 mapping stays
  ```

  Then `SECOND_BRAIN_URL=http://192.0.2.10:8050` on the Hermes side. Never use `0.0.0.0` or a public address.
- Or put a reverse proxy in front of the **API port** and keep it behind your VPN or an authenticating proxy. The
  public `/api` path of the bundled dashboard proxy is behind the sign-in and does not accept the plugin's bearer
  token; rules and examples in [reverse-proxy.md](../deploy/reverse-proxy.md). A token on the wire is the only
  credential, so use TLS on anything that is not a loopback or a private tunnel.

## 3. Create a personal token

Use a **personal** token of the person Hermes serves, not the service token `BRAIN_REST_TOKEN`: the token's scope is
the ceiling of what the plugin can read or write, and the API answers 403 for anything outside it.

**From the dashboard.** Open `http://localhost:8769`, *Settings → Memory, access & spaces → MCP tokens*, type a client
name (`hermes`), keep the scope *me and my groups*, press *Generate token* and copy it: it is shown once, the database
keeps only its hash.

**From the REST API.** The same call the dashboard makes. On a fresh memory install nobody has signed in yet, so use
the administrator secret of `.env` from the ERI host itself (it acts as the primary person; keep it off any public
path, [auth surfaces](../dev/auth-surfaces.md)):

```bash
ADMIN=$(grep '^BRAIN_ADMIN_TOKEN=' .env | cut -d= -f2-)
curl -s -X POST http://127.0.0.1:8050/v1/mcp-tokens/ \
     -H "X-Admin-Token: $ADMIN" -H 'Content-Type: application/json' \
     -d '{"name": "hermes", "user_scope": "@me"}'
# -> {"name": "hermes", "token": "sbmcp_...", "user_scope": "alice", "note": "store this token now ..."}
```

`@me` expands to the person plus the shared groups they belong to. Name rules: 2 to 64 characters, lowercase letters,
digits, `.`, `_`, `-`; a second token with the same name is refused with 409 (revoke the first). Do not ask for
`"all"`: it gives Hermes every person's data and is administrator-only. A token lasts 90 days by default (`ERI_TOKEN_DEFAULT_DAYS`) and stops working after 90 days unused
(`ERI_TOKEN_IDLE_DAYS`), so note the renewal; revoking works from the same dashboard card.

## 4. Install the plugin

From the ERI checkout, copy the plugin into the Hermes home (the directory that holds Hermes's `config.yaml` and
`.env`):

```bash
cd integrations/hermes
HERMES_HOME=/path/to/hermes-home ./sync.sh --deploy
```

In the Hermes Docker image that is the mounted data directory (`/opt/data` inside the container): copy into its host
side. Run `./sync.sh` without arguments later to see whether the installed copy still matches the repository (it
reports, it never overwrites). Then select the provider in Hermes's `config.yaml` and restart Hermes:

```yaml
memory:
  provider: second-brain
```

The plugin needs only `requests`, which Hermes already has. The directory and provider name `second-brain` are the
product's old name; they were not renamed (see the next section).

## 5. Configure it

Put these in `$HERMES_HOME/.env` (the plugin reads the process environment first, then that file, because Hermes does
not export its `.env` to plugins).

| Variable | Required | Meaning |
|---|---|---|
| `SECOND_BRAIN_URL` | yes | base URL of `eri-brain-api` from step 2 (no trailing path) |
| `SECOND_BRAIN_TOKEN` | yes | the personal token from step 3 |
| `SECOND_BRAIN_SCOPE_MAP` | yes, to do anything | JSON, platform identity to brain scopes (step 6). Empty means nobody is recognised: nothing personal is read or written |
| `SECOND_BRAIN_SOUL_SCOPE` | no | scope that holds the agent's own memories (`category: soul`). Empty means no soul section. Skip it for a first install |
| `SECOND_BRAIN_LLM_URL`, `SECOND_BRAIN_LLM_MODEL` | no | OpenAI-compatible endpoint (ending in `/v1`) and model that distil durable facts (step 8). Unset means no distillation; conversation logs are still archived |
| `SECOND_BRAIN_LLM_API_KEY` | no | bearer key for that endpoint |
| `SECOND_BRAIN_LLM_MAX_TOKENS` | no | default 3072; a reasoning model spends part of it before it answers |
| `SECOND_BRAIN_DATA_DIR` | no | where the spool and the trace live; default `$HERMES_HOME/second-brain` |
| `SECOND_BRAIN_TRACE` | no | `1` writes a lifecycle trace to the data directory (see step 9 and the privacy note) |
| `SECOND_BRAIN_PREFETCH_WAIT`, `SECOND_BRAIN_BLOCK_WAIT`, `SECOND_BRAIN_LOCATION_TIMEOUT` | no | waits in seconds, defaults 5, 2 and 2.5 |

**Legacy names.** `SECOND_BRAIN_*`, the plugin directory `second-brain` and the provider name come from the product's
earlier name (the Second Brain, now ERI Brain). They were **not renamed** on purpose: they are in every existing
Hermes `.env` and `config.yaml`, and a rename would break those installs for nothing. Use them as written.

## 6. Map your identity to your scopes (single-user recipe)

Hermes tells the plugin who is talking (a platform id, a chat id, or only the platform). The scope map says which brain
scopes that identity may read and write. It is **fail-closed**: an identity that is not in the map reads and writes
nothing personal.

Lookup order: the chat id, then the sender id, then `platform:<name>`. A group chat therefore never inherits its
sender's personal scope.

Worked example for one person, `alice`, who is the primary person of the install, with no shared group. Replace the
two ids with the ones Hermes reports for you (step 9 shows how to read them):

```bash
SECOND_BRAIN_SCOPE_MAP='{"<alice-dm-id>": {"read_users": ["alice"], "write_user": "alice"}, "platform:api_server": {"read_users": ["alice"], "write_user": null}}'
```

- `<alice-dm-id>` is your own direct-message id: Hermes talks to you, so it reads and writes `alice`.
- `platform:api_server` is the fallback for a platform that sends no sender id: it may read `alice` but
  `write_user: null` means it never writes.
- With a shared group, list it in `read_users` (`["alice", "family"]`) and keep `write_user` on the person.
- Writes happen only for a known identity in the `primary` agent context (never from cron, sub-agents or flushes), and
  only into that identity's `write_user`.
- `location_user` is an opt-in per identity and must be one of its `read_users`; leave it out and no location is ever
  shown.

`alice` is the person's lowercase user id in ERI (the one you chose at install). Every scope in the map must be inside
the token's scope from step 3.

## 7. Native provider or plain MCP

The same brain can reach Hermes in two ways. Pick one per Hermes instance; mixing them makes the model recall twice.

| | Native provider (this page) | Plain MCP (`http://<host>:8767/mcp`) |
|---|---|---|
| Recall | automatic: relevant memories and documents are fetched for every question, before the model answers | the model decides when to call `search_memories` or `ask_brain` |
| Writing | automatic: durable facts are distilled when the conversation ends or the context is compressed, with a `fact_key` so a new value replaces the old one | the model decides when to call `add_memory` |
| Persona | injected into the system prompt for the person talking | none |
| Who is talking | the scope map, per chat and per sender | one token, one person |
| Needs | the plugin, REST access (step 2), an LLM for distillation | an MCP endpoint and a token: [connect an AI client](memory-profile.md#connect-an-ai-client) |
| Fits | one Hermes serving several chats or people | a single person, and you want to control what is stored |

Choose MCP if you do not want anything written without the model asking for it. Choose the native provider if you want
the memory to work without the model having to remember to use it.

## 8. Which LLM for distillation

Distillation is a short JSON-extraction job that runs off the hot path, at the end of a conversation. Point
`SECOND_BRAIN_LLM_URL` and `SECOND_BRAIN_LLM_MODEL` at the **same OpenAI-compatible endpoint you gave the installer**
(`LLM_BASE_URL` in ERI's `.env`) and use the model of `LLM_MODEL_FAST` (or `LLM_MODEL` when that is empty). In the
memory profile there is no reasoning model, so there is nothing else to choose: a small fast chat model is the right
tool, and a reasoning model only costs more time and tokens for the same facts.

- The URL must be reachable **from Hermes**: a container name that resolves inside ERI's network does not resolve from
  another host, so use the same address you used in step 2.
- A local endpoint keeps the conversation on your machine. A hosted endpoint receives the raw text of the conversation
  it is asked to distil: decide that knowingly.
- Facts without a `fact_key` are discarded, and a model that returns nothing is a normal outcome, not an error.

## 9. Verify

1. Turn the trace on once: `SECOND_BRAIN_TRACE=1`, restart Hermes, talk to it from your account. `trace.log` in the
   data directory shows `initialize ... platform=... chat_id=... scope_read=... write=...`: those are the ids to put
   in the scope map, and `scope_read` tells you the map matched. An empty list means "not recognised".
2. Tell Hermes a durable fact ("I now work from the Lyon office on Tuesdays") and end the conversation.
3. Ask the brain for the memories of `alice` and look at where they came from:

   ```bash
   curl -s -H "Authorization: Bearer $SECOND_BRAIN_TOKEN" \
        "$SECOND_BRAIN_URL/v1/memories/?user_id=alice" | python3 -m json.tool | grep -B3 -A3 '"source_ui": "hermes"'
   ```

   Every write of the plugin carries `source_ui: hermes`; the archived conversation is a session of type
   `hermes_chat`. The dashboard's memories tab shows the same rows.
4. Start a new conversation and ask for the fact back: it should arrive in the prompt before the model answers.
5. Turn the trace off again (`SECOND_BRAIN_TRACE=0` or remove it).

Nothing arrives? In order: `SECOND_BRAIN_URL` and token from the Hermes side (`curl .../health`), an empty
`scope_read` in the trace (the map does not match the ids), a 403 in the Hermes log (the token's scope is narrower than
the map), `SECOND_BRAIN_LLM_*` unset (logs are archived but no facts are written).

## 10. Privacy of the spool and the trace

- When a conversation ends, the plugin first writes it, **raw**, to `spool.jsonl` in `SECOND_BRAIN_DATA_DIR`, then
  distils and archives it in the background. The entry is removed once the brain accepts it; if the brain is down or
  Hermes stops first, the conversation stays there and is retried at the next start.
- There is **no age-based retention**: the spool is bounded by size (500 entries, 5 MiB, oldest dropped first), not by
  time. A brain that stays unreachable leaves raw conversations on that disk until you fix it or delete the file.
- Put the data directory on storage with the same protection as the Hermes home, and include it in your disk-erasure
  and backup policy. It is outside the plugin directory, so a plugin installed as a symlink never puts it in a
  `git add`.
- `trace.log` is off by default because it contains platform ids and chat ids. It truncates itself at 1 MB.
- Inside the brain, the archived conversation log is stored as a session of the person in `write_user`, so treat it as personal data of
  that person.

## Tested against

The plugin's tests (`cd integrations/hermes && python -m pytest tests -q`) run in CI with doubles for the HTTP client
and the LLM and load the plugin from the repository. **They are not run against a live Hermes**, and no Hermes version
is pinned yet: if Hermes changes its provider hooks, the first sign is the trace staying empty (step 9). Report what
you run it against in an issue; that is how a tested version gets written here.
