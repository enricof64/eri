# Self-hosting ERI

The shortest honest path from «I have a machine» to «ERI runs and I can back it up». Each step
links to the page that holds the detail.

## 1. Pick a machine

- Linux, macOS (Docker Desktop) or a NAS such as Unraid; 8 GB of RAM for Docker is a comfortable
  floor for the core. Platform notes: [Install by platform](install/README.md).
- The memory core is two containers on a new install (PostgreSQL and `eri-core`); `essential` adds
  `brain-assist` and ingest (4 with `--topology core`, 7 with the split topology that existing installs
  keep). Counts: [Modular install](operate/modular-core.md#counts). The reranker is optional and large (about 5 GB image, amd64 only).

See how it fits together before you choose: [memory layer through MCP](how-it-works/memory-via-mcp.md) (core only) and [the full stack](how-it-works/full-stack.md).

## 2. Pick a model

| You have | Do this |
|---|---|
| An OpenAI-compatible endpoint (OpenAI, OpenRouter, LiteLLM, Ollama, vLLM, llama.cpp…) | Put its URL and model names in `.env` ([`.env.essential`](../.env.essential)) |
| A machine with a GPU or enough RAM and no endpoint | `./install.sh --with-models`: the installer detects the hardware, picks a tier (from a 4B model on a laptop CPU to a 27B model on a 24 GB+ GPU) and runs the models for you ([tiers](install/models.md)) |
| A Mac with Apple Silicon | Run llama.cpp or Ollama natively and give its URL as `LLM_BASE_URL` ([macOS](install/macos.md)) |

The embedding model is chosen once: changing it later means re-embedding every document.

## 3. Install

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
cp .env.essential .env     # fill the model lines
./install.sh             # secrets, start, end-to-end check
```

Sizes: `--profile essential` (default; `core` is the old name), `--profile memory` (memory layer only, 2 containers),
`--profile full` (adds web search, a CalDAV calendar and tasks server, file conversion), plus `--with-rerank`,
`--with-models`. `./install.sh --dry-run` prints what it would do (profile, topology, ports, images) and changes nothing. Details and the manual path:
[Quickstart](install/quickstart.md), [Manual install](install/manual-install.md).

Add-ons (finance, health, chef…) are registered with `./install.sh --add NAME --addon-url URL`, which reads the
add-on's manifest at `/.well-known/eri-addon.json` and starts nothing ([Modular install](operate/modular-core.md)).

## 4. Expose it safely (only if you need to)

Leave the ports on `127.0.0.1` for a single machine. For other devices or the internet use a
reverse proxy with sign-in: [Deploy guides](deploy/README.md), [Privacy and security](privacy-and-security.md).

## 5. Back it up

Nightly logical dumps of the databases are shipped; the key that decrypts connector credentials
and the Markdown mirror are **not** covered by them. Read
[Backup and restore](deploy/backup-restore.md) and take a backup before every upgrade.

## 6. Keep it up to date

`git pull && bash install/upgrade.sh`, with an immutable `SB_TAG` (a `sha-<7>` or version tag): [Upgrade guide](operate/upgrade.md).
Retention (chat history, trash) and every other option: [Configuration, incl. the generated list of every variable](operate/configuration.md#complete-variable-list-generated).
