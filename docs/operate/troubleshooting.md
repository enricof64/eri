[Index](README.md)

# Troubleshooting

Each entry is a symptom, the cause the repo documents, and the fix. Every
entry comes from a file in this repository; the source is in brackets. If
your symptom is not here, read the logs first (below).

## Read the state and the logs

```bash
docker compose ps                        # state and health of every service
docker compose logs -f eri-brain-api          # follow one service; Ctrl+C to stop
docker compose logs --tail=200 brain-assist
```

Service names are the keys under `services:` in `docker-compose.yml`
(`postgres`, `eri-brain-api`, `eri-rag-api`, `eri-mcp`, `brain-assist`,
`eri-brain-dashboard`, `eri-brain-ingest`, and the profile services). Healthchecks exist
for `postgres` (`pg_isready`) and `eri-brain-api` (`/health` on port 8050). On
first start `eri-brain-api` has a 90 s grace period, because it creates its tables
and warms the embedder.

**Core topology** (the default of a new `--profile memory` install, or `--topology core`): the API, the search, the
dashboard and the MCP are roles of one container, **`eri-core`**. Use `docker compose logs -f eri-core` (lines are
prefixed `[api]`, `[rag]`, `[mcp]`, `[dashboard]`, `[supervisor]`) and `docker compose exec eri-core python -m eri_core --status`
for one line per role; where this page says `eri-brain-api`, `docker compose exec` and `logs` need `eri-core`
([modular-core.md](modular-core.md#the-core-image-eri_roles)).

## Symptoms

| Symptom | Cause | Fix |
|---|---|---|
| `docker compose up` / pull fails with `denied` | The GHCR images are private or not published yet | `docker compose build && docker compose up -d`. No token needed; every service has a `build:` section. [README, Quickstart] |
| `the pull failed … building locally instead` (installer) | Images private or registry unreachable | Normal. The local build takes 5-15 minutes. [quickstart, Troubleshooting] |
| `Docker is installed but not running` | Docker Desktop is stopped | Start it and wait for "Engine running". [quickstart] |
| `FAIL chat … HTTP 401` or "refuses the key" | Wrong or expired `LLM_API_KEY` | Fix it in `.env`, then `docker compose up -d` (or `./install.sh`). [quickstart] |
| `FAIL chat … HTTP 404` | `LLM_MODEL` is not a model that provider has | Fix `LLM_MODEL`. [quickstart] |
| `FAIL chat … URLError` / `ConnectError` | The containers cannot reach `LLM_BASE_URL`. Check a VPN or firewall. For a server on the Mac use `host.docker.internal`; on Linux that name does not exist by default: use the `docker0` gateway address or `extra_hosts: host.docker.internal:host-gateway` | Make the URL reachable from inside the containers. [quickstart] |
| `FAIL embeddings … N dimensions, ERI needs 1024` | `EMBED_MODEL` outputs another size | Use a 1024-dimension model before you use ERI. Changing `EMBED_MODEL` later means re-embedding the whole corpus. [quickstart; `.env.example`, "Modello linguistico"] |
| `not healthy: eri-brain-api …` | Startup failed, or the first start is still going | `docker compose logs eri-brain-api`. [quickstart] |
| `a postgres-data volume already exists` | `.env` was deleted but the database was kept | Restore the old `.env`, or start over with `docker compose down -v` (this deletes all data). [quickstart] |
| `port already in use` | The dashboard port is taken | Set `SB_DASHBOARD_PORT` (default 8769) in `.env`, and `CORS_ORIGINS` to match. [quickstart; `docker-compose.yml`, `eri-brain-dashboard`] |
| Tasks list is empty; "no task store linked" | No task store is connected | Link Nextcloud, CalDAV or Vikunja under *Connected modules*. [quickstart] |
| Anyone who reaches the API can claim to be any user | `BRAIN_TRUST_IDENTITY_HEADER=1` with no authenticating proxy in front of the API | Keep it `0` until a proxy really authenticates. [`.env.example`, "Nucleo"; README, Quickstart] |
| Data is written under a name that is not yours | `BRAIN_DEFAULT_USER` is not your user id | Set it before data is written. Changing it later does not move data already written. [`.env.example`, "Identità"] |
| Dashboard chat tab cannot sign in | `ASSIST_PROXY_SECRET` is empty | Set the same random value (`openssl rand -hex 32`) for the dashboard and brain-assist. [`.env.example`, "Web chat"] |
| AgentMem tab returns 403 | Only on an install that still runs the retired agentmemory gateway (SPEC §810): `AGENTMEMORY_GATEWAY_SECRET` is empty (fail-closed) | Set it, or drop the gateway: coding sessions are captured natively now |
| Phone push notifications are refused | `NTFY_PUBLIC_BASE` is empty, so push is off (fail-closed) | Set it to your ntfy/UnifiedPush server. [`.env.example`, "Install-specific"] |
| Browser notifications can't be turned on (the bell says the server has them off) | `WEBPUSH_ENABLED` is not `1`, or the VAPID private key / `WEBPUSH_SUBJECT` is missing or invalid (`GET /v1/app/webpush/config` names the reason) | Generate keys with `brain-assist/scripts/webpush_vapid.py`, set the variables in `brain-assist.env`, restart `brain-assist`. [SPEC §434] |
| iPhone notifications do not arrive, or the app cannot register them | The `APNS_*` variables or the `.p8` key are missing/invalid (`GET /v1/app/push/apns/config` names the reason), or Apple refuses the credentials | Follow [apns-setup.md](apns-setup.md); the register route answers 501 until the server is configured. [SPEC §460] |
| Paperless documents are not indexed | Owner not in `PAPERLESS_USER_MAP`; `PAPERLESS_UNMATCHED=quarantine` holds them | Map the owner, or set `PAPERLESS_UNMATCHED` to a user. [`.env.example`, "Instradamento"] |
| Container refuses to start, mentions connector secrets | `CONNECTOR_ENCRYPTION=required` and a secret is stored in clear or cannot be decrypted | Encrypt the secrets as in [backup-restore.md §6.2](../deploy/backup-restore.md#62-enabling-it-on-an-existing-installation), or set `warn` while you do. [`.env.example`, "connector secrets"] |
| First start of the reranker is slow | The `rerank` profile downloads about 2 GB of weights | Wait. Search works without it; it ranks worse. [README, Quickstart] |
| `migrate.py` exits 1 with `CHECKSUM DIVERSO` (`[drift]`) | A migration that was already applied has been edited | Put the original file back. Do not edit released migrations. `--allow-checksum-drift` only repairs a broken environment. [`packages/brain_core/db/README.md`] |
| `[missing]` in `migrate.py` output | A version in the database has no file on disk, typical of a downgrade of the code | Run the newer image. [`packages/brain_core/db/README.md`] |
| `eri` on macOS: `EHOSTUNREACH` to a LAN server | macOS "Local Network" privacy blocks `node` | In *System Settings → Privacy & Security → Local Network*, turn your terminal off and on, then quit it with Cmd+Q. [`apps/eri-cli/cli/README.md`] |
| All data gone after `docker compose down` | `down -v` deletes the named volumes; plain `down` keeps them | Restore from a dump ([backup-restore.md §5](../deploy/backup-restore.md#5-restore-procedure)). The Markdown mirror is not rebuilt by re-running ingest. [quickstart, Day 2] |

## Still stuck

- Collect `docker compose ps` and the last 200 lines of the failing service's log.
- Read [`docs/install/quickstart.md`](../install/quickstart.md)
  for the guided-install messages.
- For anything reachable from outside your LAN, check
  [`docs/deploy/`](../deploy/README.md) before you change exposure settings.
