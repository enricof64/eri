# Manual install, profiles and environment

Moved out of the README: the manual path (without `install.sh`), the optional compose profiles, volumes and image pinning. The guided install is in [Quickstart](quickstart.md).

## Quickstart

**Guided install (recommended):** `./install.sh` sets up ERI on macOS (Docker
Desktop) or Linux. It asks for your OpenAI-compatible endpoint, generates the
internal secrets, starts the services and checks them end to end. Pick the
size when it asks, or up front with `--profile essential|full|custom` (`core` still works): **essential**
(default: ERI Brain alone, four containers in the core topology (the default for a new install), seven with `--topology split`), **full** (core plus web search,
calendar and tasks on a bundled CalDAV server, file conversion: nothing of
yours behind them) or **custom** (asks about each piece; without a terminal
use `--with-search`, `--with-calendar`, `--with-convert`, `--with-rerank`).
With `-y` / `--non-interactive`, or when there is no terminal, it never asks and
installs **essential** unless you pass `--profile` (or set `ERI_PROFILE`). Add
the rest piece by piece; *Settings → Features* shows what each row of the table
above still needs. The step-by-step guide is
[`docs/install/quickstart.md`](../install/quickstart.md). Platform notes (Linux, macOS, Unraid) and the ERI_HOST_PLATFORM profile: [`docs/install/README.md`](../install/README.md). The manual path follows.

> [!IMPORTANT]
> **One from-scratch install so far.** On 2026-10-21 the guided install ran on
> a clean Apple-Silicon Mac, following only the docs: about 7 minutes, every
> check green. One run is
> not many: expect to hit something on other hardware. Two things worth knowing
> in advance:
>
> - **The images live on GHCR and are public.** If `docker compose
>   up -d` fails while pulling, build them yourself — every service
>   also carries a `build:` section, so `docker compose build` needs no token.
> - **The reranker is optional** (`rerank` profile). On first start it
>   downloads roughly 2 GB of model weights (the image itself is about 5 GB, and
>   amd64 only). Search works without it; it just ranks worse.
>
> If you do run it, [say what broke](https://github.com/enricof64/eri/issues) —
> that report is the most useful contribution to this project right now.

```bash
git clone https://github.com/enricof64/eri.git
cd eri
cp .env.example .env
```

Fill in the handful of variables that are genuinely required:

| Variable | What it is |
|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | The database. Any long password. |
| `BRAIN_ADMIN_TOKEN` | Administrative access to the APIs. Generate with `openssl rand -hex 32`. |
| `BRAIN_REST_TOKEN` | The service token containers use to talk to each other. Same generator. |
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | Your OpenAI-compatible endpoint, reachable **from the containers** (behind a VPN such as Tailscale or WireGuard: keep it on, Docker Desktop uses it). Leave the key empty for local servers that do not ask for one. |
| `LLM_MODEL_FAST` / `LLM_MODEL_DEEP` | Optional (empty = `LLM_MODEL`): a small model for background jobs and a reasoning model for long jobs. brain-assist, eri-brain-ingest and the code maps take their endpoint and models from these `.env` values; a name set in `brain-assist.env` (`ASSIST_MODEL`, `LITELLM_BASE`...) wins. |
| `EMBED_MODEL` | The embedding model. Choose carefully — see the warning above. |

Then:

```bash
docker compose up -d
```

and open the dashboard at `http://localhost:8769`. From there: connect your
services under **Settings → My connections**, confirm the model configuration,
and trigger the first ingest.

That starts seven containers: PostgreSQL, the two APIs, the ingest
scheduler, the dashboard, `eri-mcp` (the Brain and the Coding MCP servers in
one container: `MCP_ENDPOINTS`, default both) and brain-assist (port `8790`;
its model, voice and search settings go in an optional `brain-assist.env`, see
the comments in `docker-compose.yml`). The guided install's minimal profile
starts the same seven but serves the Brain MCP only (`MCP_ENDPOINTS=brain`);
`--with-coding-mcp` adds the Coding one. Without the assistant:
[the memory profile](memory-profile.md).
Nothing else is needed to have a working brain. Optional profiles sit on top:

```bash
docker compose --profile auth up -d          # OIDC login + OAuth MCP endpoints
docker compose --profile code up -d          # code-graph tooling
docker compose --profile rerank up -d        # reranker (image ~5 GB, amd64 only, plus ~2 GB of weights at first start); also set RERANK_URL=http://reranker:7997
docker compose --profile search up -d        # web search (SearXNG); also set SEARXNG_URL=http://searxng:8080 in brain-assist.env
docker compose --profile calendar up -d      # bundled CalDAV server: calendar and tasks without Nextcloud
docker compose --profile convert up -d       # file conversion to PDF (Gotenberg); also set CONVERT_URL=http://gotenberg:3000
docker compose --profile chef up -d          # Chef agent tool server (experimental)
docker compose --profile finance up -d       # Finance agent tool server (experimental)
docker compose --profile health up -d        # Health agent tool server (experimental)
```

Each agent profile then needs its `scripts/register.py` run once, and its URL
trusted in brain-assist (`MCP_BROKER_TRUSTED` / `MCP_USER_CONNECTORS`, documented
in [`.env.example`](../../.env.example)). `wa-bridge` is the `whatsapp` profile; ERI
Code and the contacts stack are the overlays `docker-compose.code.yml` and
`docker-compose.contacts.yml` ([`docs/deploy/README.md`](../deploy/README.md));
`noop-bridge` has its own folder.

For anything reachable from outside your LAN, read
[`docs/deploy/`](../deploy/README.md) first: reverse proxy (Caddy, nginx,
Traefik), OIDC providers, backup and restore.

Leave `BRAIN_TRUST_IDENTITY_HEADER=0` until an authenticating proxy is actually
in front of the API. On an open network, trusting that header means anyone can
claim to be anyone.

Everything the containers keep lives in named Docker volumes — the database,
the semantic graph, the Markdown mirror. `docker compose down` leaves them
alone; `docker compose down -v` deletes them, which for the Markdown mirror is
not recoverable by re-running the ingest (it is incremental, and its watermark
does not move backwards).

> [!TIP]
> `SB_TAG` pins every image of the project at once. `./install.sh` on a fresh
> machine now writes an immutable one (a release, a `sha-` tag or `local-<commit>`
> for a local build) and only falls back to `latest`, with a warning, when it
> cannot resolve it. `latest` now means the newest stable release (`dev` is main), but it still
> moves at the next release, so pin it for anything that restarts by itself. Move
> to a newer version with `git pull && bash install/upgrade.sh` (backup first:
> [upgrade guide](../operate/upgrade.md)). The same installer generates the
> connector key (`secrets/connectors/connector.key`: back it up) and enforces
> REST auth; installs made before: `./install.sh --harden`.

### Environment variables

Every variable is documented inline in [`.env.example`](../../.env.example), grouped
by purpose and explaining which ones are worth setting versus configuring from
the UI. Nothing outside the core block is mandatory: a connector left empty is
simply skipped, and the system starts anyway.
