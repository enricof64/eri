[Index](README.md)

# Upgrades and rollback

An upgrade has three parts: the images, the database schema, and the services
you run outside this stack (LiteLLM, SearXNG, Home Assistant…). Back up first,
change one thing at a time, and check each step. Run the commands in the
directory that holds `docker-compose.yml` and `.env`.

## 0. What a fresh install does, and how an older one adopts it

A fresh `./install.sh` now (a) generates the connector key, (b) enforces REST
auth after probing it, (c) pins `SB_TAG`. It touches an install that already has
a database only when you ask:

| You have | Do this |
|---|---|
| a stack installed before this change | back up the database (§2), then `./install.sh --harden`: creates the connector key (`CONNECTOR_ENCRYPTION=warn`, because secrets already stored stay in clear until you run `migrate`, [backup-restore.md §6.2](../deploy/backup-restore.md#62-enabling-it-on-an-existing-installation)), registers the service token and flips `REST_AUTH_MODE` to `enforce`, or rolls back to `log` |
| `SB_TAG=latest` in `.env` | `bash install/upgrade.sh` pins it to the tag of your checkout (the script asks for the backup) |
| your own compose (Unraid, Portainer…) | the same ideas by hand: mount the key, register `BRAIN_REST_TOKEN` as a token named `internal-services` (scope `all`, no expiry) **before** setting `REST_AUTH_MODE=enforce` |

How the hardening works (`install/harden.sh`): REST auth starts in `log` so the
first start works. `BRAIN_REST_TOKEN`, the bearer every container presents to
the others, is not a row of `mcp_tokens` on a new install, so `enforce` first
would block the stack's own traffic. The script creates the token
`internal-services` (scope `all`, never expires) through the API, replaces
`BRAIN_REST_TOKEN` in `.env` with it, checks it against `/v1/mcp-tokens/verify`,
sets `enforce`, recreates eri-brain-api and eri-rag-api and probes: no token and a
wrong token get 401, the service token gets 200, the dashboard proxy, the
brain-assist call and a memory write/search/delete work, and the mode inside
each container is `enforce`. If anything fails it puts `REST_AUTH_MODE=log`
back and exits with an error; the token stays (it works in both modes).
Take care of two things: an `internal-services` token that already exists and
is not the one in `.env` stops the script (revoke it from the dashboard
first), and a `REST_AUTH_MODE` exported in your shell overrides `.env` (it
refuses to run). Callers that send only `X-Admin-Token` and no bearer get 401 in
`enforce`: send both, as the dashboard does.

**`--harden` rotates `BRAIN_REST_TOKEN`** (it is replaced in `.env` by the registered
token). Everything inside this compose project follows by itself (only the
services that were running are recreated). Anything **outside** it that holds the old
value gets 401 once auth is enforced: host cron scripts that read the token from
a file (`BRAIN_ENV_FILE`), session hooks, the Hermes plugin, another compose file
run as a separate project (`docker-compose.code.yml`, `contacts`, `matrix`). Give them
the new value from `.env`. Never revoke the `internal-services` token from the
dashboard: every internal call would answer 401 (recovery: `REST_AUTH_MODE=log` in
`.env`, recreate eri-brain-api, `./install.sh --harden`). `.env.pre-harden` and
`.env.pre-upgrade` hold every secret: delete them once things settle.

The connector key is the other thing to look after: **if
`secrets/connectors/connector.key` is lost, every stored connector credential is
lost.** Back it up apart from the dump
([backup-restore.md §6.1](../deploy/backup-restore.md#61-the-key-where-it-lives-how-it-is-backed-up)).
eri-brain-api refuses to start without it when `CONNECTOR_ENCRYPTION=required`.

## 1. Choose the version: `SB_TAG`

`./install.sh` writes the tag for you on a fresh install: the release tag
(`1.4.2`) when your checkout is exactly `v1.4.2`, else `sha-<commit>` when
every image has it, else `latest` with a warning (registry unreachable or
private, a commit between releases). With `--build` it writes
`local-<commit>`. To move later: `git pull` (or `git checkout v1.4.2`), then
`bash install/upgrade.sh` (or `bash install/upgrade.sh 1.4.2`). It shows the
current and target tag, prints the backup command, waits for you to confirm,
keeps the old `.env` as `.env.pre-upgrade`, pulls and recreates the services.
Between the pull and the recreate it applies the pending versioned database migrations (§4) with the new image; `--no-migrate` skips that step.

Every project image uses `${SB_TAG:-latest}` in `docker-compose.yml`. Set
`SB_TAG` in `.env`. The tags CI publishes (`.github/workflows/images.yml`,
metadata step and its header comment):

| Tag | Published when | Use it for |
|---|---|---|
| `dev` | a push to `main` (only for the services whose files changed) | developers who want the newest main; moves at every merge |
| `sha-<7 chars>` | a push to `main` (only for the services whose files changed) | an exact commit; immutable |
| `1.4.2` | a stable `v*` tag, e.g. `v1.4.2` (all services are built together) | a release; the safe pin for a whole-stack upgrade |
| `1.4`, `1` | the same tag, not for a pre-release (`v1.5.0-rc.1`) | follow a minor or a major line |
| `latest` | the newest **stable** release: only a plain `vX.Y.Z` tag that is the highest stable `v*` tag moves it | the default of `${SB_TAG:-latest}`: fine to try, still pin it for an install that restarts by itself |
| `pr-<N>` | a pull request | testing only |

`latest` never follows `main` (that is `dev`), never moves for a pre-release tag
and never moves backwards when an older tag is republished
(`.github/scripts/image-channel.sh`). Until the first stable tag exists it stays
at the last image the previous pipeline published. A stable install pins
`X.Y.Z`; a developer install pins `dev` or `sha-<commit>`.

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
# the easy way:  bash install/upgrade.sh   (it does the lines below, after asking for the backup)
# by hand, in .env:  SB_TAG=1.4.2        (or sha-<commit>)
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

- **eri-brain-api, on every start.** The `ensure_*` calls in `eri-brain-api/brain_api/mounts.py`
  apply the schema of spaces (0006),
  tickets (0007), project docs (0008), token binding (0009), ticket sync (0010)
  trash (0011) and the later ones the same file lists (notes, wiki, goals, board, project faces...) when its schema is missing. Each one probes first, then runs
  its SQL file in one transaction and records it in `schema_migrations`.
  Existing schemas are left alone. The `_ensure_*` functions in `eri-brain-api/brain_api/`
  (`CREATE TABLE IF NOT EXISTS`) also run on every start.
- **brain-assist's SQLite stores** (history, agents, skills). Their runner,
  `brain-assist/assist/history/migrations.py`, applies the migrations newer than
  the recorded version when the store opens, each in a transaction.
- **`./install.sh` on a new database.** Nothing else applies `packages/brain_core/db/migrations` on its own:
  a first install without them runs without `brain_scope_grants`, `memory_proposals`, notes, wiki... (Postgres errors
  in every log, HTTP 500 on `/v1/memory-proposals/queue`). After the health checks the installer reads the state with
  `migrate.pending_report`; when **nothing** is recorded yet it runs `migrate.py` (idempotent, each file in one
  transaction) and restarts eri-brain-api. A database that already has migrations recorded is an upgrade: the installer only
  warns; `bash install/upgrade.sh` applies them (after your backup confirmation, before recreating the services), or run the runner yourself (below).
  Opt-in alternative: `ERI_AUTO_MIGRATE=1` makes eri-brain-api apply the pending ones at start.
- **`packages/brain_core/db/migrate.py`**, a versioned runner for
  `packages/brain_core/db/migrations/`. Its `--dry-run` writes nothing and lists
  what is pending. The repo says it does not run when containers start
  (`eri-brain-api/brain_api/insights.py`, a comment in the startup code). If a release adds a file to
  that folder, `install/upgrade.sh` applies it for you; with a manual upgrade run `--dry-run` before and after.
  `migrate.upgrade()` works on any database: a pre-runner install whose tables came from the old `ensure_*` (nothing recorded) gets every file applied once, safely, because each migration is re-runnable.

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
automatically, and a newer eri-brain-api **re-applies** migrations 0006 and later when
it starts. So the order matters: stop eri-brain-api, undo the schema, set the old
`SB_TAG`, then `up`.

Before any upgrade: take the backup of §2 and keep it until the new version has
run for a while. The table of migrations that cannot be undone (their way back is
the backup, not a script):

| Migration | Undo | Why not |
|---|---|---|
| `0001_baseline` | none | the schema everything else stands on; undoing it drops the whole database |
| `0003_scope_grants` | none | grants given or taken away after it live only in `brain_scope_grants`; dropping the table silently changes who can read whose memories |

Every other migration has a `rollback/` file (or an `-- irreversible` line, which adds a row to the table above), proven by CI to restore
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
| eri-brain-api, eri-brain-mcp, eri-brain-ingest, brain-assist | `RAG_API_URL` | `http://jarvis-rag-api:8771` |
| eri-brain-dashboard | `RAG_UPSTREAM` | `http://jarvis-rag-api:8771` |
| eri-brain-api, eri-rag-api | `EMBED_MODEL` | the embedding alias in use (was `jarvis-embed`; the code default is now `local-embed`, see below) |
| brain-assist | `OPS_RAG_CONTAINER` | `jarvis-rag-api` |
| brain-assist | `BRAIN_AGENT_USER` | `jarvis` (the agent's id in the registry, hidden from the app's personal views) |
| coding MCP (and its OAuth twin) | `MCP_SERVER_NAME`, `CODING_DISPLAY_NAME` | `jarvis-coding`, `Jarvis Coding` |
| host cron, `scripts/*.py` | `LLM_MODEL`, `CRON_METRICS_JOB` | `jarvis`, `cron_jarvis` |
| host cron, `update-graphs.sh` | `GRAPHIFY_IMAGE` | `second-brain-jarvis-coding-mcp:local` |

What keeps working without any variable:

- `HERMES_PUSH_URL` / `HERMES_PUSH_SECRET` are read when `ERI_PUSH_URL` /
  `ERI_PUSH_SECRET` are unset (eri-brain-api, eri-brain-ingest and the host scripts).
- `MAIL_JARVIS_*` are read when the matching `MAIL_AUTOREPLY_*` is unset; the
  job still answers to `POST /v1/internal/jobs/mail-jarvis`; an existing
  `/data/mail_jarvis_state.json` is kept as the state file. Each of these
  fallbacks is read-only and logs one `deprecated:` line per process; set the
  neutral names (`MAIL_AUTOREPLY_*`, job `mail-autoreply`, a copy of the state
  file at `/data/mail_autoreply_state.json`) and the lines stop.
- The agent id stored in the registry and the grants: unchanged, no migration.
- The RAG table and its indexes are renamed by migration `0026_rename_rag_table`
  (reversible). Stop `eri-brain-ingest` and `eri-rag-api`, back up, run
  `packages/brain_core/db/migrate.py`, then start the new images: `eri-rag-api`
  refuses to start while the old table exists. The host checklist is in
  `docs/operate/rename-rag-table.md`.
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
- The Android wake word is now «Hey ERI» or «Ehi ERI» (`brain.wakeWord.*` in
  `apps/brain-android/androidApp/build.gradle.kts` still sets a build's own phrase);
  a stored value that is no longer offered becomes the default, on the phone and
  on the server, with no action needed.

### Embedding and reranker names: `local-embed` / `local-rerank`

The code defaults for `EMBED_MODEL` and `RERANK_MODEL` are now `local-embed` and
`local-rerank` (names starting with `eri-` are reserved for the ERI Brain model;
the rest is `local-*`). Both are only defaults: any value set in `.env`, the
compose file or the settings wins, and the old names (`eri-embed`,
`reranker`) keep working wherever the endpoint still serves them. They are the same
vector space, so nothing is re-embedded.

Safe order, because a default naming an alias that does not exist yet fails at
the first embedding call:

1. **First add the aliases to the router, then restart it.** LiteLLM: add
   `local-embed` and `local-embed-cpu` (same parameters as `eri-embed` and
   `eri-embed-cpu`, `mode: embedding`) and the fallback
   `local-embed: ["local-embed-cpu"]`; restart LiteLLM and check
   `GET /v1/models` lists them. Keep the old entries as compatibility aliases.
2. **Reranker.** It is called directly on `RERANK_URL`, not through LiteLLM, so the
   name must be served by whatever answers there: with the bundled Infinity
   service `--served-model-name` is now `local-rerank` (recreate the `reranker`
   container together with the API images, or set `RERANK_MODEL=reranker` until
   you do); with llama-swap add `aliases: [local-rerank]` to the reranker model
   (llama-swap reloads on config change, do it when the GPU is idle).
3. **Only then deploy the code** that uses the new defaults.
4. An install that sets `EMBED_MODEL` / `RERANK_MODEL` explicitly needs no
   change and can move name by name, at its own pace.

## 8. Web search is off unless you configure it

`SEARXNG_URL` and `FIRECRAWL_URL` used to default to `http://SearXNG:8080` and
`http://firecrawl-api:3002`; they now default to empty, and an empty
`SEARXNG_URL` means ERI does not offer the web tools at all. If you relied on
the old defaults, set the URLs explicitly (in `brain-assist.env`) **before**
updating, or use the bundled one: `COMPOSE_PROFILES=search` and
`SEARXNG_URL=http://searxng:8080` (or `./install.sh --with-search`).

## Which image does a deploy use? `scripts/image-for-commit.sh`

CI gives an image the tag `sha-<7>` of the main commit that built or promoted it (`.github/workflows/images.yml`). Since
2026-12-26 **every** main push also gives that tag to the services it did not touch (the newest identical earlier image is
re-tagged: same digest, no rebuild), and the Publish queue is one group per commit, so no run is dropped any more. Older
commits (and any gap that still appears, e.g. a Publish that failed) are covered by the helper:

```
scripts/image-for-commit.sh brain-assist                 # for origin/main
scripts/image-for-commit.sh eri-brain-api 3f9a2c1        # for a given commit
# -> sha-5895873 sha256:8ecd51a6... ghcr.io/<owner>/<repo>/eri-search:sha-5895873@sha256:8ecd51a6...
```

It prints the exact `sha-<commit>` tag when it exists, otherwise the newest commit before it (first-parent history, plus the
head of each merged PR, whose image the merge promotes) that has a tag **and** whose service paths are identical
(`git diff --quiet` over the pathspecs of `.github/images.json` plus the common list in `images.yml`). Deploy the printed
`image@digest`: no guessing, no manual directory diff. Exit 1 means no identical image exists: run Publish (or build). Exit 2
means the registry could not be read. With `--retag` it also creates `sha-<commit>` at that digest (what `images.yml` does on
every main push). Needs `docker` logged in to GHCR when the packages are private, and git history (a shallow clone is deepened).

`dev` is the newest main for the services the last pushes touched; it is not a deployment tag.
