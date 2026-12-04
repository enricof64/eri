# Owner actions: reliability audit of 2026-12-04

The pull request fixes what the repository can fix. Everything below changes the **host** (a
disk, swap, a cron entry, a container) and is deliberately NOT done by the PR: run it yourself,
in this order, when you are at the machine. Nothing here is urgent to the second except the first
two; `<...>` are values of your installation.

Findings are the audit's numbers (R1 to R15, A and D from the earlier audits).

## 1. Install what the PR ships

The PR adds generic, tested templates in [`scripts/host/`](../../scripts/host/). Your live
scripts are not in git; merge the template logic into them (keep a `.bak` of each) rather than
overwriting, because they carry your paths and exclusions.

| Template | Replaces / patches | Fixes |
|---|---|---|
| `restic-backup.sh` | the nightly restic job | R7 (lock), R8 (live PGDATA, raw tables) |
| `gitops_guard.py` + `infra_notify.py` | `notify()` and `mem_ok()` of the compose deploy script | R1, R2, A2, A3 |
| `alert_policy.py` | the policy block of the Alertmanager bridge | R3, A9 |
| `alert-rules.example.yml` | merge into the Prometheus rules | R3, R7, R10 |

### 1.1 Backup (R7, R8)

```bash
cp <backup-script> <backup-script>.bak-$(date +%Y%m%d)
# Configure the template through the host env file (no secrets in it):
#   BACKUP_PATHS, BACKUP_EXCLUDES (your current --exclude list), DUMP_DIR,
#   PG_DATA_DIRS="<the live mem0 Postgres data directory>"   <- the new exclusion
#   RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE, PUSHGATEWAY_URL, ERI_INFRA_URL
# The signing secret HERMES_INFRA_SECRET stays in the 0600 token file (BRAIN_ENV_FILE).
bash scripts/host/restic-backup.sh      # one supervised run; expect exit 0
```

Check afterwards that the new snapshot no longer contains the Postgres directory and that the
dump directory is in it:

```bash
restic ls latest | grep -c '<live postgres dir>'      # expect 0
restic ls latest | grep -c '<dump dir>'                # expect > 0
```

Privacy decision of 03/12: the raw tables (`capture_events`, `brain_phone_sms`, `raw_*`) are left
out of the dump on purpose (`BACKUP_EXCLUDE_RAW=1` in `scripts/backup-db.sh`). Excluding the live
data directory is what makes that decision true for the restic repository too. **Old snapshots
still hold the directory.** To drop them, once you accept losing the old restore points:

```bash
restic snapshots --group-by host
restic forget --group-by host --keep-last 1 --keep-weekly 0 --keep-monthly 0 --prune   # destructive
```

Do this only after one new snapshot has passed `restic check` and a restore drill.

A gentler way that keeps every restore point (restic 0.15 or later; check `restic version`):

```bash
restic rewrite --exclude '<live postgres dir>' --forget --dry-run     # review, then drop --dry-run
restic prune
```

### 1.2 Gitops compose deploy (R1, A2, A3)

In the deploy script (`compose-deploy.py` on your host):

1. Replace the body of `notify()` with `infra_notify.post('compose-deploy', status, text)` and set
   `ERI_INFRA_URL=http://<brain-assist host>:8790/v1/internal/push/infra` in its environment (the
   old target was the stopped Hermes port, so every failure alert has been lost since October).
2. Replace `mem_ok()` and the "postponed" branch with `gitops_guard.decide(state, read_meminfo(), notify)`:
   `run` runs the deploy, `postpone` skips this tick, `force` runs it anyway (after 72 h of
   postponements by default: `GUARD_FORCE_AFTER`; set it to `0` to never force).
3. Call `state.reset()` after a successful deploy.
4. Fix the Forgejo fetch failure (`Permission denied (publickey)`) with a persistent key and
   `known_hosts` for the cron user, and alert after N consecutive fetch failures the same way.

The guard now trusts `MemAvailable`: with compressed swap a full swap is not pressure.

**The first run after installing the guard deploys every compose change queued since 10/11.** Run
the deploy script in its `DRY` mode first and read what it would recreate; do it at a quiet hour.

### 1.3 Alerts (R3, A9)

```bash
# merge the groups of scripts/host/alert-rules.example.yml into your rules file, then:
promtool check rules <rules file>
curl -X POST http://<prometheus>:9090/-/reload
```

The Alertmanager bridge image bakes its policy into `app.py`: replace its `critical-only` branch
with `alert_policy.decide(alert, PRIORITY_MAP)` (warnings go out at ntfy priority 2, once per
6 h per alert; resolved warnings stay silent), rebuild the image and recreate the container.
Verified on 04/12 against the live Prometheus: `node_btrfs_device_unused_bytes` exists (the
audit's 2 MiB) and the cache and Docker mountpoints are single series. The Pushgateway IS scraped
(other jobs' `cron_*` series are there) but holds **no backup series**: the live backup script
pushes bodies without a final newline (`$(cat <<EOF)` strips it, and the `cron_*` literal never had
one), which the Pushgateway refuses while `curl -s ... || true` hides the error. The ready patch in
the plans folder fixes the pushes too; the template ends every body with a newline. That is why
`BackupStale` has an `absent()` half: **it fires as soon as the rules are installed, until the
backup pushes a metric** (run the backup once by hand after patching). Run `promtool check rules` before the reload. Point the `BackupStale` rule at the real metric your pushgateway job exposes
(`backup_last_success_timestamp` is the template's name: `BACKUP_METRIC_PREFIX`).

## 2. Disk, swap, memory (R2, R3)

Nothing of this is in the repository's reach.

```bash
# R3. The cache volume is at 92-95% with ~2 MiB unallocated on btrfs: ENOSPC on metadata froze the host once.
btrfs filesystem usage /mnt/cache
du -xh --max-depth=2 /mnt/cache/appdata | sort -h | tail -25
ls <worktrees dir>        # finished worktrees:  git -C <clone> worktree remove <path>
ls <compose dir>/*.bak* | wc -l         # ~400 compose backups: keep 30 days
docker system df; docker image prune -a --filter "until=720h"    # review before running
# Reclaim chunks, at night after the backups (I/O heavy). Start low and repeat:
btrfs balance start -dusage=10 /mnt/cache
btrfs balance start -musage=10 /mnt/cache
```

```bash
# R2. Swap 100% for weeks: swap-ricicla.sh skips because it wants 2x + 4 GB "available".
# The rule is wrong for zram (the swap is compressed RAM: ~7 GB real for 31 GB nominal).
# Edit its threshold to compare against the COMPRESSED size (see /sys/block/zram0/mm_stat, field 3),
# then run it once by hand at a quiet hour:
bash <swap-ricicla.sh>
# Memory caps for the containers that have none (litellm, the mail server, the proxy):
#   add mem_limit and memswap_limit = mem_limit in their compose files, then `docker compose up -d <service>`.
```

## 3. Services

| What | Why | Command |
|---|---|---|
| LiteLLM key for the base model | R4: on 04/12 the key had no access to `local-nothink` (403 `key_model_access_denied`); `/health/deep` now names the alias | LiteLLM admin: add the model to the key's `models`, or issue a new key; update `LITELLM_KEY`/`LLM_API_KEY` of brain-assist |
| `HEALTH_LLM_CRITICAL=1` in the brain-assist environment | with the new generation probe a model that cannot answer should turn the health red, not "degraded" | compose env, then `docker compose up -d brain-assist` |
| Fallback group for the generative aliases (R5) | llama-swap fails the first start of the resident model and LiteLLM has no fallback for it | in the LiteLLM config add `fallbacks: [{"<base alias>": ["<alias on another swap group>"]}]`; keep it on a different group so the prompt cache prefix is not shared |
| `OPS_HEALTH_KEYS` | still lists a service that has been stopped for two months | remove that key from the list in the compose file of brain-assist (it is not in the repository's compose) |
| Cron for the model probe (R4) | the generation probe only runs when `/health/deep` is called; without a caller the gauge goes stale (`AssistGenerationProbeStale`) | `*/15 * * * * /usr/bin/curl -s --max-time 60 -o /dev/null http://<brain-assist>:8790/health/deep` (or a Healthchecks ping on its 200/503) |
| Prometheus scrape of the new `/metrics` | brain-assist `:8790/metrics` and mem0-api `:8050/metrics` (counts only, no auth: keep them on the internal network) | add two `static_configs` targets and reload |
| Docker log retention (R14) | `max-file: 1` loses the night's history after one rotation | `daemon.json` or per-service `logging: {options: {max-size: 50m, max-file: "3"}}` |
| Postgres role (D7) | the application role is superuser | `ALTER ROLE <app role> NOSUPERUSER;` after checking nothing needs `CREATE EXTENSION` (the extension exists) |
| `ingest_jobs` space (D5) | prune does not return disk | `VACUUM FULL ingest_jobs;` once, at a quiet hour (takes an exclusive lock) |
| pgvector library/catalog mismatch (D6) | 0.8.6 library, 0.8.2 catalog | `ALTER EXTENSION vector UPDATE;` in the database, once |

### Before deploying the statement timeouts

Not verified against the live database (the audit session could not query it). Run once, read only,
and raise `PG_STATEMENT_TIMEOUT_MS` (or set it to `0`) for any service whose request-time queries
get close to the limit (60 s eri-rag-api, 120 s mem0-api):

```sql
SELECT left(replace(query, E'\n', ' '), 100) AS q, calls, round(max_exec_time/1000) AS max_s
FROM pg_stat_statements ORDER BY max_exec_time DESC LIMIT 25;
```

## 4. What the PR changed in the services (for the deploy)

* **brain-assist**: `/health/deep` now probes a real completion per model (cached 5 min,
  `HEALTH_GEN_CACHE_S`, timeout `HEALTH_GEN_TIMEOUT_S`; `HEALTH_GEN_MODELS` limits it to the aliases you list) and lists the failing alias as
  `llm:<alias>`; new `GET /metrics`. The image copies one more file (`brain_core/prom.py`).
* **eri-rag-api**: `/v1/jobs/claim` dead-letters an expired lease after the 8th attempt and backs
  off between re-claims; the batch embedder no longer retries text by text when the embedder is
  down and has a total deadline (`EMBED_TOTAL_DEADLINE_S`, 300 s); Postgres connections carry
  `connect_timeout` 5 s and `statement_timeout` 60 s (`PG_CONNECT_TIMEOUT_S`,
  `PG_STATEMENT_TIMEOUT_MS`; the startup DDL and prune are exempt).
* **mem0-api**: the same connection timeouts (statement timeout default 120 s); `GET /health/deep`
  (database + pending migrations: `degraded`, never a refusal to start), a startup log line when
  migrations are pending, `GET /metrics`.
* **Run migrations before deploying**: `python packages/brain_core/db/migrate.py --dry-run`
  must report 0 to apply; `/health/deep` of mem0-api is the check afterwards.

## 5. Left open

* PITR and `data_checksums` for Postgres (D11) need a re-initialised cluster or `pg_checksums`
  offline: a planned maintenance, not a patch.
* HMAC replay protection of the internal webhooks (R11) needs every sender updated at once.
* HNSW on `halfvec` (D4) is a data migration with a re-index of 18 GB.
