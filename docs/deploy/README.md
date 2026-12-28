# Deployment documentation

Operational documentation for running ERI on a machine that is not the
author's: exposing it safely, wiring it to an identity provider, and getting it
back after a disaster.

| Document | What it answers |
|---|---|
| [`reverse-proxy.md`](reverse-proxy.md) | How to put the dashboard behind a reverse proxy without opening the identity hole. The two-port model and why the port — not a header — decides who you are, then concrete configurations for **Caddy**, **nginx** and **Traefik**. |
| [`oidc.md`](oidc.md) | How to turn on OIDC login with oauth2-proxy: the container flags and why each one, client setup for **Pocket ID**, **Authentik** and **Keycloak**, how an email becomes a scope, and the traps this project has already paid for. |
| [`backup-restore.md`](backup-restore.md) | What is stateful, what the shipped scripts protect, what they do **not** protect, how to back up and restore, and how to prove the restore works. |
| [`desktop-login.md`](desktop-login.md) | ERI Desktop signs in through the system browser (passkeys do not work in an embedded web view): the one route the reverse proxy must send around the login, the Caddy snippet, the rate limit, the threat model. |
| [`tracker-webhooks.md`](tracker-webhooks.md) | Optional: GitHub webhooks for tracker sync — the one public path, routed around the login proxy (no `--skip-auth-route`), the Cloudflare rule, the self-test. Polling works without it. |
| [`graceful-restart.md`](graceful-restart.md) | Restarting brain-assist without killing live work: the SIGTERM sequence, the shutdown budget inside `stop_grace_period`, `scripts/deploy-when-idle.sh`, the restart counters in `/health/deep`. |
| [`../operate/`](../operate/README.md) | upgrades, rollback, troubleshooting, configuration reference |
| [below](#what-is-in-the-compose-files-and-what-is-optional) | which services are optional, which profile or overlay turns each on |

Read them in that order if you are deploying from scratch: the reverse proxy is
a precondition for OIDC being meaningful, and both are worth having in place
before you have data worth restoring.

## What is in the compose files, and what is optional

`docker-compose.yml` is the per-service stack (the **split** topology): PostgreSQL, eri-brain-api,
eri-rag-api, eri-mcp (the Brain and the Coding MCP servers, one container), brain-assist,
eri-brain-dashboard, eri-brain-ingest. `./install.sh` writes `COMPOSE_FILE` and `ERI_TOPOLOGY` to `.env`, so
plain `docker compose` commands see the same set. Everything else is off until you ask for it. Overlay files
change the set:

- `docker-compose.core.yml` (topology `core`): the API, search, dashboard and MCP in ONE container, `eri-core`;
  the old service names keep resolving on the network ([`../operate/modular-core.md`](../operate/modular-core.md)).
  `docker-compose.core-mcp.yml` adds the MCP in a container of its own (`eri-core-mcp`) for an endpoint you publish.
- `docker-compose.memory.yml` (no assistant: [`../install/memory-profile.md`](../install/memory-profile.md)).
- `docker-compose.mcp-split.yml` (split topology only): the two MCP servers in two containers
  (`eri-mcp` for the Brain, `eri-mcp-coding` for the Coding MCP), for split exposure.
- `docker-compose.models.yml` (+ `docker-compose.models-gpu.yml`): the bundled models, added by `install.sh --with-models`
  ([`../install/models.md`](../install/models.md)).

| How you turn it on | Services | What for |
|---|---|---|
| `--profile auth` | `brain-auth` (and the OAuth fronts of `eri-mcp`, which start by themselves when `OIDC_*` and the public URLs are set) | OIDC login, MCP over OAuth ([`oidc.md`](oidc.md)) |
| `--profile rerank` | `reranker` | cross-encoder rerank of search results |
| `--profile search` | `searxng` | web search ([`../install/web-search.md`](../install/web-search.md)) |
| `--profile calendar` | `radicale`, `caldav` (CalDAV) | calendar and tasks without Nextcloud |
| `--profile code` | `codegraph` | code graph for the coding MCP |
| `--profile whatsapp` | `wa-bridge` | WhatsApp channel ([`../brain-assist/whatsapp-pairing.md`](../brain-assist/whatsapp-pairing.md)) |
| `--profile convert` | `gotenberg` | office/HTML → PDF conversion |
| `--profile browser` | `browser-agent`, `browser-egress` | ERI's browser (SPEC §157) |
| `--profile chef` / `finance` / `health` | `chef-agent` / `finance-agent` / `health-agent` | packaged agents, experimental |
| `-f docker-compose.code.yml` | `code-docker-proxy`, `code-runner`, `code-egress`; `code-hostd` with `--profile code-host`; `code-sandbox` image with `--profile code-image` | **ERI Code**, experimental (SPEC §25, §27). Needs two host folders and four secrets: see the file's header |
| `-f docker-compose.contacts.yml` | `monica`, `monica-db`, `vdirsyncer` | a Monica run by this stack, synced with your Nextcloud contacts. Skip it if you already run Monica: set `MONICA_URL` |
| `-f docker-compose.video.yml --profile video` | `livekit` (and the wiring of `brain-assist`) | the media server of **video-call links**, off by default; also set `VIDEO_CALLS_ENABLED=1` ([`../operate/video-calls.md`](../operate/video-calls.md)) |

Overlays combine: `docker compose -f docker-compose.yml -f docker-compose.code.yml
-f docker-compose.contacts.yml --profile auth up -d`.

Not shipped: LiteLLM, the model servers, and the services ERI reads from
(Nextcloud, Paperless, Immich, Home Assistant…).

**Names in the reference installation.** The author's machine predates this
file and keeps some historical container names: `postgresql16-mem0` for
`postgres`, `sb-reranker` for `reranker`, compose project `second_brain`, and
secrets as files instead of env values. They are the same services. Some
defaults still carry the historical names: the compose overrides the one that
matters at run time (`RERANK_URL` → `http://reranker:7997`). The maintenance
scripts that `docker exec` into the database (`scripts/backup-db.sh`,
`scripts/restore-drill.sh`, `scripts/insights.py`, `scripts/backfill-*.py`…)
read the container from `PG_CONTAINER`, default `second_brain-postgres-1` (the
name Compose gives the `postgres` service here); the reference installation
sets `PG_CONTAINER=postgresql16-mem0`.
The compose project name `second_brain` is kept here too (volume names
`second_brain_*` depend on it).

## Pin the versions of the services you bring

`docker-compose.yml` pins the project's own images through `SB_TAG`. LiteLLM
(and Home Assistant, Mealie…; SearXNG too, unless you use the optional `search` profile) are **yours**, outside this stack, and
deserve the same treatment: never a moving tag like `main-latest`. LiteLLM in
particular sits on the path of every assistant turn, and an unplanned update
can change tool calling or streaming for everything at once.

```yaml
  litellm:
    # a release tag (pick a `-stable` one from the LiteLLM releases page) ...
    image: ghcr.io/berriai/litellm:main-vX.Y.Z-stable
    # ... or, stricter, the digest of the image you tested:
    # image: ghcr.io/berriai/litellm@sha256:<digest>
```

`docker image inspect <image> --format '{{json .RepoDigests}}'` prints the
digest of what you run today. Update on purpose: change the pin, run a chat
turn with a tool call, keep the previous pin to roll back.

## Scope and honesty

These documents describe the system as it is, with citations to the file and
line that implement each claim. They were written by reading the repository, not
by operating a deployment: **no command in them was executed while writing**,
and every section ends with an explicit "what is not verified". A procedure
nobody has run says so.

The security reasoning behind all of it lives in
[`../identity/`](../identity/) — `oauth2-proxy.md` (flags and the
GHSA-7x63-xv5r-3p2x advisory) and `verify.sh` (the read-only checker). Those are
in Italian: they are internal engineering records, not installation
documentation. Everything under `docs/deploy/` is in English, like the README,
CONTRIBUTING and [`../i18n.md`](../i18n.md).

## Gaps these documents found

Real defects and missing pieces, uncovered while documenting. Roadmap material,
not fixed here:

1. ~~**`OIDC_DEFAULT_SCOPE` defaults to the author's user id**~~ — **fixed
   2026-08-13**: it now follows `BRAIN_DEFAULT_USER`, like every other identity
   fallback in the project. Kept here because the guide was written against the
   old behaviour, and because it is the clearest example of what this list is
   for: documenting a system honestly is a way of finding its defects.
2. ~~**Pocket ID's non-standard token endpoint is hard-coded**~~ — **fixed
   2026-10-20**: `AUTH_MODE=oidc` on the MCP servers now reads the provider's discovery
   document (or `OIDC_AUTHORIZATION_ENDPOINT` / `OIDC_TOKEN_ENDPOINT` / `OIDC_JWKS_URI`)
   and keeps Pocket ID's paths only as the fallback
   ([`shared/brain_oauth.py`](../../shared/brain_oauth.py), [`oidc.md`](oidc.md)).
3. **No automated backup of most persistent state** — the Markdown mirror,
   Kuzu, Monica's attachment store and vdirsyncer's sync state
   have no script at all. Two of those cannot be reconstructed from anything
   else ([`backup-restore.md`](backup-restore.md) §3.1).
4. **The restore drill never restores onto a fresh cluster**, and the nightly
   dump carries no cluster globals — the exact scenario a backup exists for is
   the one never rehearsed ([`backup-restore.md`](backup-restore.md) §3.2).
5. **The drill does not check the user registry or the grants table.** A dump
   that restores the memories perfectly and `brain_users` empty passes — and an
   empty registry means every authenticated request answers 403.
6. **Backups are unencrypted, single-copy, on the same host as the data**, and
   contain every connector credential in cleartext
   ([`backup-restore.md`](backup-restore.md) §6).
7. **The backup scripts still fix some names.** The postgres container is
   configurable (`PG_CONTAINER`, plus `BACKUP_DIR` and `CRON_MONITOR`, read from
   the environment or `SB_HOST_ENV`), but the database and role names (`mem0`),
   the Monica container, and the default Unraid notification command are fixed
   ([`backup-restore.md`](backup-restore.md) §4.1).
8. **If the API port is published on the LAN**, it
   lets anyone holding a valid MCP token forge an identity header and bypass
   nginx entirely — keep it unpublished
   (see [`reverse-proxy.md`](reverse-proxy.md) §2).
