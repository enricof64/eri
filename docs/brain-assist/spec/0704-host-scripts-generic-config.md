## 704. Host cron scripts: generic in the repo, one local configuration file (2026-11-27, branch `chore/sb-scripts-generic`)

Ten scripts that run from a host's crontab existed twice: the generic one in the
repository and a copy on the machine with names, paths, container and model aliases
written into it. The daily drift check (installed scripts vs checkout) was red for
ten of them, and three of the host copies were also *newer* (an improvement that
never reached the repository). Decision: the repository scripts stay generic and
read everything installation-specific from one plain file on the host, so that
installed and repository copies are byte-identical.

### 704.1 Contract

- **Host file.** `SB_HOST_ENV`, default `/boot/config/second-brain-host.env`, plain <!-- privacy-guard: allow -->
  `KEY=value` lines, read only if it exists; a variable already in the environment
  wins. Python: `scripts/_secrets.py` loads it at import, before computing its own
  paths, so every script that imports it sees the values. Shell: the same ~12-line
  reader at the top of `backup-db.sh`, `restore-drill.sh`, `update-graphs.sh` (no
  `source`: a data file must not run code). Template: `second-brain-host.env.example`
  (placeholders only). Secrets stay in the token file named by `BRAIN_ENV_FILE`.
- **New variables.** `SB_MAIL_PREFIX` (subject prefix, default `ERI`),
  `BACKUP_KEEP_DAYS` (14), `BACKUP_PG_DUMP` (1), `BACKUP_REQUIRE_MOUNT` (empty = no
  check), `GRAPHIFY_IMAGE_CONTAINERS` (`eri-coding-mcp`), `GRAPHIFY_LLM_BASE_URL`
  (the address as the throwaway container sees it: `LLM_BASE_URL` would be wrong
  there when it says `localhost`), `SB_IO_REMAP_FROM`/`SB_IO_REMAP_TO` (empty = off).
  Existing ones now also settable from the file: `BRAIN_ENV_FILE`,
  `SECOND_BRAIN_ENV_FILE`, `BRAIN_DIR`, `PG_CONTAINER`, `LLM_*`, `CRON_METRICS_JOB`,
  `BRAIN_DEFAULT_USER`, `BRAIN_OWNER_NAME`, `WEALTHFOLIO_CONTAINER`, `ERI_PUSH_URL`.
- **Improvements ported from the reference host** (the 06/09 and later changes):
  `backup-db.sh` can skip the postgres dump (another job owns it), has a configurable
  retention and an optional mount guard that aborts instead of writing into the
  root filesystem; `restore-drill.sh` accepts `mem0-*` and `mem0_*` dump names;
  `update-graphs.sh` asks the live container for its image (no pinned tag, no
  default that no container uses: it fails loudly), supports the I/O path remap,
  the night deadline (`GRAPHIFY_DEADLINE`), `GRAPHIFY_ONLY`, partial runs (exit 76 is
  not a failure; an error only after `GRAPHIFY_STALE_DAYS`), `cp -p` of the graph,
  larger default budgets and the model alias `local-nothink` (convention: the `eri*`
  names are reserved to the ERI Brain model, the base LiteLLM model is `local-*`).
  `graphify_guard.py` and its test come from the same host: the shell script depends
  on them (exit codes 75/76, deadline, per-file call share).
- **`wealth-snapshot.py`** pushes through brain-assist (`ERI_PUSH_URL`, then the
  legacy `HERMES_PUSH_*` names of the compose env file, then the local default);
  Hermes is not involved. It also loads the host file before computing `BRAIN_DIR`.
- **Not changed on purpose.** The two alarm subjects «consolidation starved» and
  «memory hygiene decay» keep the fixed `ERI —` prefix (the reference host sent them
  that way); the English prompts stay English (the host copies had Italian ones).

### 704.2 Tests and what is verified

- `tests/test_host_env_scripts.py`: loader (file fills the environment, environment
  wins, missing file, syntax); the four LLM jobs run against the fake mem0-api/LLM
  with an invented file and send the configured model, use the configured subject
  prefix and metrics job; `full-consolidation.py` runs `psql` in the configured
  container; `health_insights.py` and `wealth-snapshot.py` resolve owner, files and
  push route; a scan that no script contains a host path, a private address, a
  model literal or a fixed user.
- `tests/test_host_env_shell.py`: the three shell scripts run for real against a fake
  `docker`: retention, no postgres dump, container name, mount guard, environment
  beats file, drill finds `mem0_*` dumps, image from the first live container,
  explicit image skips the lookup, no image fails, remap mounts the remapped folder
  at the original path.
- `tests/conftest.py` pins `SB_HOST_ENV` to a missing file at collection time, so a
  real host file on the machine running the tests can never leak into them.
- Outside the repository (values of the reference host, not committed): the host
  scripts and these scripts, given the proposed file, were run against the same
  fakes and gave identical requests, prompts, model, notifications and metrics
  (four Python jobs; `backup-db.sh`, `restore-drill.sh`, `update-graphs.sh` by their
  `docker` calls).
- Not verified: a night of real jobs on the host, the real push of `wealth-snapshot.py`
  and `health_insights.py`, the real `docker image` lookup in `update-graphs.sh`.
- Operator guide: `docs/operate/host-scripts.md` (and `.it.md`).
