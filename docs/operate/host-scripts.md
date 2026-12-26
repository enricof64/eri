# Host cron scripts and the host configuration file

A few ERI Brain jobs run from the host's crontab, not in a container:
`scripts/consolidate.py`, `hierarchy.py`, `memory-hygiene.py`,
`full-consolidation.py`, `weekly-digest.py`, `health_insights.py`,
`wealth-snapshot.py`, `backup-db.sh`, `restore-drill.sh` and `scripts/graphify/update-graphs.sh`. The scripts in the repository are **generic**: they contain
no name, path, container, model alias, address or topic that belongs to one
installation. Everything that does is read from **one plain file on the host**,
outside the repository.

## What to configure

1. Copy [`second-brain-host.env.example`](../../second-brain-host.env.example)
   to a place that survives reboots and is not under version control. The default
   path is `/boot/config/second-brain-host.env` (a persistent location on <!-- privacy-guard: allow -->
   Unraid); set `SB_HOST_ENV` in the cron environment to use another.
   **Never put secrets in this file**: `/boot` is FAT32 on Unraid, which has no
   permissions (everything is world-readable). Secrets go only in `BRAIN_ENV_FILE`
   (`/etc/second-brain/cron-tokens.env`, mode 0600); `scripts/_secrets.py` warns on
   stderr (key name only) when it finds a secret-looking key in a world-readable
   file. Values are `KEY=value`, with no escapes: one matching pair of surrounding
   quotes is removed, any other quote character is part of the value.
2. Edit the values. Every variable is optional and has a neutral default, shown
   in the example; set only what differs on your machine. The groups are:
   - **where things live**: `BRAIN_ENV_FILE` (the token file of the jobs),
     `SECOND_BRAIN_ENV_FILE` (the compose env file), `BRAIN_DIR`, `CRON_MONITOR`;
   - **who and what**: `BRAIN_DEFAULT_USER`, `BRAIN_OWNER_NAME`, `PG_CONTAINER`,
     `WEALTHFOLIO_CONTAINER`;
   - **the model**: `LLM_BASE_URL`, `LLM_MODEL` (required, no default), and for
     the graph update `GRAPHIFY_LLM_BASE_URL` (the address as the throwaway
     container sees it) and `GRAPHIFY_MODEL`;
   - **notifications**: `SB_MAIL_PREFIX` (subject prefix), `CRON_METRICS_JOB`,
     `ERI_PUSH_URL`;
   - **backups**: `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `BACKUP_PG_DUMP`,
     `BACKUP_REQUIRE_MOUNT`;
   - **graph update**: `GRAPHIFY_IMAGE` or `GRAPHIFY_IMAGE_CONTAINERS`,
     `SB_IO_REMAP_FROM` / `SB_IO_REMAP_TO`.
3. Keep **secrets out of it**. API keys and the REST token stay in the token file
   that `BRAIN_ENV_FILE` points to, and the push secret in the compose env file.
   The host file holds only names and paths.

Format: `KEY=value` lines, comments with `#`, no shell syntax (no `$VAR`, no
command substitution). A variable already present in the environment of the job
wins over the file, so a one-off `BACKUP_DIR=/tmp/x scripts/backup-db.sh` does
what it says. A missing file is the normal case on a fresh install: the defaults
apply.

## Why a file and not edits to the scripts

Each person customises **their own** values without touching the repository: the
scripts are the same everywhere, the file differs. Updating is then a plain copy
of the repository scripts over the installed ones; nothing local is lost because
nothing local lives in them.

Two jobs deserve a note:

- `backup-db.sh` dumps postgres by default. If another job on your machine
  already owns the postgres dumps, set `BACKUP_PG_DUMP=0` so the same data is not
  stored twice; the script then only dumps MariaDB. `restore-drill.sh` finds the
  newest `mem0-*.sql.gz` **or** `mem0_*.sql.gz` in `BACKUP_DIR`, so both jobs must
  write to the same folder. Set `BACKUP_REQUIRE_MOUNT` to the mountpoint of the
  disk the dumps go to (an array disk, for instance): if it is not mounted the job
  aborts instead of filling the root filesystem.
- `scripts/graphify/update-graphs.sh` finds its base directory from `BRAIN_DIR`; without it, from its own
  location (two levels above `scripts/graphify/`, or the script's own folder if it sits directly in the base).
  Keep the four files of the folder together and put `BRAIN_DIR=<base>` in the cron line to be explicit, for example
  `BRAIN_DIR=/srv/brain /srv/brain/scripts/graphify/update-graphs.sh`. It takes its image from the running coding-MCP container
  (`GRAPHIFY_IMAGE_CONTAINERS`) and fails loudly if there is none; it never falls
  back to a tag written by hand. `SB_IO_REMAP_FROM`/`SB_IO_REMAP_TO` make the job
  read and write under another prefix of the same files (for example a disk
  instead of a FUSE share) while the graphs keep citing the original paths.

## The drift check

A machine that runs the jobs from a copy of the repository scripts usually has a
check that compares the files cron executes with the repository checkout and
turns red when they differ (in the reference installation: `sb-scripts-drift`,
a daily job that `cmp`s each script named in the cron files against the same
path in the clone). Before the host file existed, every locally customised
script differed forever. Now the rule is simple: **the installed scripts must be
byte-identical to the repository**, and what is local goes in the host file. A
red drift check means someone edited an installed script by hand: move the change
into the host file, or into a pull request if it helps everyone, and copy the
repository version back.

Deploy together everything the scripts import (`scripts/_secrets.py`,
`scripts/_spaces.py`, and for the graph update `scripts/graphify/graphify_guard.py` and `build-index.py`): a newer
script with an older `_secrets.py` fails at night with an `AttributeError`.

## Testing a configuration

```bash
SB_HOST_ENV=/path/to/second-brain-host.env python3 -c \
  "import sys; sys.path.insert(0,'scripts'); import _secrets as s; print(s.llm_chat_url(), s.llm_model(), s.owner(), s.pg_container(), s.mail_prefix())"
```

The repository tests (`tests/test_host_env_scripts.py`,
`tests/test_host_env_shell.py`) run the jobs against fakes with an invented
configuration and check that each value ends up where it is used.

## Checking that an older backup restores and upgrades

`scripts/restore-upgrade-check.sh DUMP.sql[.gz]` loads a Postgres dump into a throwaway container
(`tmp-eri-restore-upgrade-pg`, memory-capped, bound to 127.0.0.1, removed on exit), applies the pending
versioned migrations, and checks that a second dry run has nothing left to apply and the core tables
exist. It complements `restore-check.py` (the file is a complete dump) and `restore-drill.sh` (it loads);
run it before relying on a backup taken by an older release. Needs docker and python3 with psycopg2.

## No amounts in job output or pushes

`wealth-snapshot.py` prints only counts (accounts valued, outgoing movements) and its push message says that the snapshot is ready,
with no figure. A cron wrapper that posts the job output to a monitoring service therefore stores no amount there. If your host
copy of the script is older than the repository copy, replace it: the numbers belong in the snapshot document and the app only.
