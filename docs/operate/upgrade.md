[Italiano](upgrade.it.md) · [Index](README.md)

# Upgrades and rollback

An upgrade has three parts: the images, the database schema, and the services
you run outside this stack (LiteLLM, SearXNG, Home Assistant…). Back up first,
change one thing at a time, and check each step. Run the commands in the
directory that holds `docker-compose.yml` and `.env`.

## 1. Choose the version: `SB_TAG`

Every project image uses `${SB_TAG:-latest}` in `docker-compose.yml`. Set
`SB_TAG` in `.env`. The tags CI publishes (`.github/workflows/images.yml`,
metadata step and its header comment):

| Tag | Published when | Use it for |
|---|---|---|
| `sha-<7 chars>` | a push to `main` (only for the services whose files changed) | an exact commit; immutable |
| `1.4.2`, `1.4`, `1` | a `v*` tag, e.g. `v1.4.2` (all services are built) | a release; the safe pin for a whole-stack upgrade |
| `latest` | a push to the default branch | nothing you deploy: it moves |
| `pr-<N>` | a pull request | testing only |

Caveat from the CI header (`images.yml`): after a merge, only the services
that changed receive the new `sha-` tag; the others keep their last one. An
`SB_TAG=sha-<commit>` may therefore not exist for every service. A `v*` tag
builds all of them.

## 2. Back up first

1. Dump the database. Replace `mem0` with your `POSTGRES_USER` and `POSTGRES_DB`:

   ```bash
   docker compose exec -T postgres pg_dump -U mem0 mem0 | gzip > "backup-$(date +%Y%m%d-%H%M).sql.gz"
   ```

2. Know what the dump does not cover. `markdown/`, `agentmemory/`, the Kuzu
   graph and others have no backup script
   ([backup-restore.md §3.1](../deploy/backup-restore.md#31-state-with-no-backup-at-all)).
   Copy those volumes yourself if you need them.

## 3. Upgrade

```bash
# in .env:  SB_TAG=1.4.2        (or sha-<commit>)
docker compose pull
docker compose up -d
docker compose ps                # every service Up; "healthy" where a healthcheck exists
```

`pull` matters: the project images use `pull_policy: missing`, and the compose
file has no `pull_policy: always`. Compose does not re-download a tag it
already has, so `pull` is what fetches a moving tag. A new `SB_TAG` value is
downloaded by `up` anyway.

The database image is pinned in `docker-compose.yml`
(`pgvector/pgvector:…-pg16-bookworm@sha256:…`). Going from PostgreSQL 16 to
17 is not an in-place upgrade: the compose file says a dump and restore is
needed.

## 4. How database migrations run

Three mechanisms apply schema changes, all in the code:

- **mem0-api, on every start.** The `ensure_*` calls in `mem0-api/mem0api/mounts.py`
  apply the schema of spaces (0006),
  tickets (0007), project docs (0008), token binding (0009), ticket sync (0010)
  and trash (0011) when its schema is missing. Each one probes first, then runs
  its SQL file in one transaction and records it in `schema_migrations`.
  Existing schemas are left alone. The `_ensure_*` functions in `mem0-api/mem0api/`
  (`CREATE TABLE IF NOT EXISTS`) also run on every start.
- **brain-assist's SQLite stores** (history, agents, skills). Their runner,
  `brain-assist/assist/history/migrations.py`, applies the migrations newer than
  the recorded version when the store opens, each in a transaction.
- **`packages/brain_core/db/migrate.py`**, a versioned runner for
  `packages/brain_core/db/migrations/`. Its `--dry-run` writes nothing and lists
  what is pending. The repo says it does not run when containers start
  (`mem0-api/mem0api/insights.py`, a comment in the startup code). If a release adds a file to
  that folder, run `--dry-run` before and after the upgrade.

Every migration of `packages/brain_core/db` is **reversible or says it is
not** (the convention and the CI gate are in that folder's README): it has a
`rollback/NNNN_name.sql`, or a `-- irreversible: <reason>` line, and a CI job
applies all of them up, undoes the reversible ones newest-first comparing the
schema at every step, and applies them again. `migrate.py` never runs a down;
you do, with `scripts/migrate-down.sh` (§5). Read each file's header before
running it: the default of `rollback/0011_trash.sql` deletes the trashed tickets
and comments, and the header explains the alternative. Not covered: the SQLite
stores of brain-assist (history, agents, skills) have their own runner and no
down.

## 5. Rollback

Rolling back the **images** is simple; the **schema** is not rolled back
automatically, and a newer mem0-api **re-applies** migrations 0006 and later when
it starts. So the order matters: stop mem0-api, undo the schema, set the old
`SB_TAG`, then `up`.

Before any upgrade: take the backup of §2 and keep it until the new version has
run for a while. The table of migrations that cannot be undone (their way back is
the backup, not a script):

| Migration | Undo | Why not |
|---|---|---|
| `0001_baseline` | none | the schema everything else stands on; undoing it drops the whole database |
| `0003_scope_grants` | none | grants given or taken away after it live only in `brain_scope_grants`; dropping the table silently changes who can read whose memories |

Every other migration (0004-0014) has a `rollback/` file, proven by CI to restore
the exact previous schema. `python3 scripts/migrations_gate.py --table` prints the
current table; a new irreversible migration adds its row here.

The command, for the last N migrations (it asks for the backup first):

```bash
bash scripts/migrate-down.sh -n 2 --dry-run          # the plan, and the exact backup command
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "backup-$(date +%Y%m%d-%H%M).sql.gz"
bash scripts/migrate-down.sh -n 2 --backup-file backup-20261116-1200.sql.gz
# then: SB_TAG=<the old tag> in .env, and
docker compose up -d
```

1. See what ran. If the table exists, this lists the migrations and their dates:

   ```bash
   docker compose exec -T postgres psql -U mem0 -d mem0 -c "SELECT version, applied_at FROM schema_migrations ORDER BY version;"
   ```

2. Put the previous `SB_TAG` back in `.env`, then `docker compose up -d`.
3. If the new release applied a migration the old images cannot use, either
   run `scripts/migrate-down.sh` (above), or the matching `rollback/NNNN_*.sql` by
   hand with `psql -v ON_ERROR_STOP=1 --single-transaction -f …` (as its header says), or
   restore the dump from step 2 ([backup-restore.md §5.2](../deploy/backup-restore.md#52-restore-the-databases)).
   A restore loses everything written after the dump.
4. If you turned on connector encryption (`CONNECTOR_KEY_FILE`) in the newer
   version, decrypt first, as described in
   [backup-restore.md §6.4](../deploy/backup-restore.md#64-rollback). An older
   image would send ciphertext as a password.

The repo tests that each down restores the schema, not that an older image runs
on a newer one. Treat
that as unverified: keep the dump until the new version has run for a while.

## 6. Pin the services you bring

LiteLLM and the other services outside this stack are yours to pin. Use an
exact tag or a digest, never a moving tag like `main-latest`. See
[deploy/README.md, "Pin the versions of the services you bring"](../deploy/README.md#pin-the-versions-of-the-services-you-bring).

## 7. Installs from before the rename (Jarvis → ERI)

The project used to be called Jarvis. Container names, model aliases and ids
saved in the database keep the name they were created with: nothing on a
running server has to be renamed. The code now defaults to `eri-*` names, so an
install whose services still carry the old names sets these variables (the
value is the name the install already uses):

| Service | Variable | Value on an old install |
|---|---|---|
| mem0-api, mem0-mcp, mem0-ingest, brain-assist | `RAG_API_URL` | `http://jarvis-rag-api:8771` |
| mem0-dashboard | `RAG_UPSTREAM` | `http://jarvis-rag-api:8771` |
| mem0-api, eri-rag-api | `EMBED_MODEL` | the embedding alias in use (was `jarvis-embed`) |
| brain-assist | `OPS_RAG_CONTAINER` | `jarvis-rag-api` |
| brain-assist | `BRAIN_AGENT_USER` | `jarvis` (the agent's id in the registry, hidden from the app's personal views) |
| coding MCP (and its OAuth twin) | `MCP_SERVER_NAME`, `CODING_DISPLAY_NAME` | `jarvis-coding`, `Jarvis Coding` |
| host cron, `scripts/*.py` | `LLM_MODEL`, `CRON_METRICS_JOB` | `jarvis`, `cron_jarvis` |
| host cron, `update-graphs.sh` | `GRAPHIFY_IMAGE` | `second-brain-jarvis-coding-mcp:local` |

What keeps working without any variable:

- `HERMES_PUSH_URL` / `HERMES_PUSH_SECRET` are read when `ERI_PUSH_URL` /
  `ERI_PUSH_SECRET` are unset (mem0-api, mem0-ingest and the host scripts).
- `MAIL_JARVIS_*` are read when the matching `MAIL_AUTOREPLY_*` is unset; the
  job still answers to `POST /v1/internal/jobs/mail-jarvis`; an existing
  `/data/mail_jarvis_state.json` is kept as the state file.
- The database table `jarvis_rag` and its indexes, the agent id stored in the
  registry and the grants: unchanged, no migration.
- The images are now published as `eri-rag-api` and `eri-coding-mcp` (the
  source folders have the same names). The `jarvis-rag-api` and
  `jarvis-coding-mcp` packages on the registry stop receiving new tags but are
  not deleted: an install pinned to one of their `sha-` tags keeps working, and
  moving to a newer release means changing the image name and the tag together.
  A compose that renames the service can keep the old hostname reachable with a
  network alias (`aliases: [jarvis-rag-api]`) while its clients move over.
- Inside ERI Code sessions the owner's MCP servers are now called `eri-brain`
  and `eri-coding` (runner, egress proxy and sandbox policy change together:
  deploy code-runner, code-egress and the sandbox image as one).
- The Android wake word is still the word the bundled keyword model knows
  («Jarvis»); see `brain.wakeWord.*` in `apps/brain-android/androidApp/build.gradle.kts`.

## 8. Web search is off unless you configure it

`SEARXNG_URL` and `FIRECRAWL_URL` used to default to `http://SearXNG:8080` and
`http://firecrawl-api:3002`; they now default to empty, and an empty
`SEARXNG_URL` means ERI does not offer the web tools at all. If you relied on
the old defaults, set the URLs explicitly (in `brain-assist.env`) **before**
updating, or use the bundled one: `COMPOSE_PROFILES=search` and
`SEARXNG_URL=http://searxng:8080` (or `./install.sh --with-search`).
