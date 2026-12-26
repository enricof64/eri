# scripts/

Repository tooling, one line per script, by role. Most take `--help`. The jobs under "Nightly and weekly memory jobs"
and "One-off maintenance" act on a running stack's databases: read the header of the file before running one.

## Before you push (CI mirrors)

- `precheck.sh` / `precheck.py`: run, offline and in seconds, only the CI checks your change can turn red.
- `word-guard.py` (+ `word-guard-baseline.txt`): the project's former name must not come back into the repository.
- `docs-link-check.py`: fail when a relative Markdown link points to a file that is not tracked.
- `docs-language-check.py` (+ `docs-language-baseline.txt`): English-first guard for docs and user-facing catalogues.
- `spdx-headers.py`: check or add the SPDX licence line on every tracked source file.
- `env-audit.py`: audit every environment variable the stack reads; `--write` generates `docs/operate/env-reference.md` and `.env.full` locally (git-ignored, never commit them); `--check` validates the sources.
- `ui-lint.mjs` (+ `ui-lint-baseline.json`): regex guard of the dashboard's non-negotiable constraints.
- `i18n-check.mjs`, `i18n-lint.mjs`: validate the translation catalogues (ICU syntax, placeholders, plurals) and keep them in step with the code.
- `i18n-generate.mjs`, `i18n-import.mjs`, `i18n-lib.mjs`, `i18n.test.mjs`: generate the per-platform catalogues from `i18n/src`, import translations back, shared helpers and their test.
- `migrations_gate.py`: every database migration is reversible or says it is not.
- `migrations_roundtrip.py`: apply and roll back every migration on a throwaway Postgres.
- `privacy-guard/`: the guard that blocks personal data from entering the repository (fingerprints, pre-publish scan, agent hooks).

## SPEC and documentation tooling

- `spec-new.py`: create the next SPEC section (`docs/brain-assist/spec/NNNN-slug.md`); the only way to get a new number.
- `spec-sections.py`: check the SPEC folder and generate its index.
- `spec-renumber.py`: renumber a section (after CI reports a duplicate number).
- `spec-rescue.py`: carry the SPEC sections of an old branch over to the one-file-per-section layout.
- `spec-split.py`: the one-time conversion of the monolithic SPEC into one file per section (history).
- `_spec.py`: helpers shared by the `spec-*.py` scripts.
- `changelog.py`: generate `CHANGELOG.md` from release tags and Conventional Commit subjects.
- `connectors-catalog.py`: generate the catalogue of connectors.
- `render-diagrams.sh`: regenerate the README diagrams (`docs/img/*.mmd` to light/dark SVG).
- `make-install-demo.py`, `readme-demo/`, `readme-gifs/`: record the README and install GIFs.
- `rename-codemod.py`: the one-off codemod of the `mem0-*` to `eri-*` service rename (SPEC 947); kept so a branch that predates it can be re-run.
- `repo-inventory.py`: the repository inventory report (what is primary, what is a mirror).
- `finance-contract-kt.py`: embed the finance contract's example responses in the Kotlin demo source.
- `fetch-dashboard-fonts.mjs`: download the dashboard's self-hosted fonts.

## Release and going public

- `public-launch.sh`: the GitHub settings to apply when the repository becomes public (runbook: `docs/dev/going-public.md`).
- `public-launch-redact-texts.py`: find and fix private details in the text of pull requests, comments and releases.
- `github-hook-ranges.py`: keep the public proxy's list of GitHub webhook source ranges current.
- `lock-requirements.sh`: regenerate every `<service>/requirements.lock`.
- `ios-verify-all.sh`, `ios-chat-shots.sh`: the iOS verification checklist and simulator screenshots (run on a Mac).

## Operating a deployment (backup, deploy, health)

- `backup-db.sh`: nightly consistent dump of the databases.
- `code-sandbox-icc.sh`: firewall rules (and a reachability check) that stop ERI Code sandboxes talking to each other while the gateway stays reachable.
- `restore-drill.sh`: monthly proof that the dump is restorable.
- `db-migration-rehearsal.sh`: rehearse pending migrations and a rollback on a copy of the live schema.
- `migrate-down.sh`: undo the newest database migrations of a compose project, with a backup as a pre-condition.
- `sqlite-snapshot.py`: consistent snapshots of the SQLite stores.
- `eri-export.py`: one export mechanism for every module (plain files plus a `MANIFEST.json`), with `verify` and a restore hook (`docs/dev/eri-export.md`).
- `deploy-when-idle.sh`: recreate brain-assist only when it is not running a turn.
- `container_updates.py`: container update snapshot for the dashboard.
- `host/`: host-level helpers: restic backup, alert rules and policy, the memory guard of the gitops compose deploy, and the signed infra-webhook client.
- `_secrets.py`: the one place cron scripts read their credentials from.
- `perf/dashboard-load.py`: measure the dashboard's load time.

## Nightly and weekly memory jobs

- `consolidate.py`, `full-consolidation.py`: the nightly "sleep" pass and the weekly deep one.
- `hierarchy.py`: weekly memory hierarchy (scenarios and persona).
- `memory-hygiene.py`: monthly review of memories for duplicates and stale facts.
- `memory-supersession-report.py`: daily report of memory supersessions, with an alarm.
- `insights.py`, `health_insights.py`, `weekly-digest.py`: the generated insights, the weekly health layer and the proactive digest.
- `wealth-snapshot.py`: wealth snapshot into the Second Brain.
- `_spaces.py`: work spaces for the nightly jobs.

## One-off maintenance and migrations (dry-run unless `--apply`)

- `eri-files-migrate`: copy a WebDAV tree into ERI Files spaces (read-only on the source, resumable, verified, dry run unless `--apply`); runbook in `docs/operate/files-migration.md`. `scripts/eri-files-migrate paperless ...` does the same for a document manager (originals + metadata), see `docs/dev/eri-files-docmanager-import.md`.
- `backfill-categories.py`, `backfill-fact-keys.py`, `backfill-rag-categories.py`: fill a missing category, fact key or RAG tag on old data.
- `memory-chain-flatten.py`, `memory-factkey-restore.py`, `memory-doc-classify-dryrun.py`: repair or inspect memory supersession chains and classification.
- `migrate-agent-owner.py`, `migrate-projects-to-spaces.py`, `reconcile-connections.py`, `relabel-ownership.py`: move data to a newer ownership or project model.
- `agentmemory-migrate.py`: move the agentmemory data into the native capture store.
- `siyuan_to_wiki.py`: import SiYuan notebooks into the native wiki.
- `photo-geo-backfill.py`, `monica-avatar-proposal.py`: geotag photos from the GPS timeline; propose CRM avatars (proposal only).

## Evaluation and demo

- `eval/`: the assistant's evaluation runner and cases.
- `voice/`: build a cue pack (the assistant's short spoken phrases) with your own voice; `voice-eval/`: replay recorded audio to count turn-taking errors in a noisy room.
- `demo-seed.py`: seed a running stack with a small synthetic household (every module); `demo_world.py` is its pure generator, `demo-seed-files.py` and `demo-seed-finance.py` the loaders for ERI Files and Finance.
