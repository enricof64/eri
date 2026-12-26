# Cleanup candidates: throw-away scripts and old experiments

Audit of 2026-12-19 over `scripts/`, `brain-assist/scripts/`, `eri-brain-ingest/eval/`, `apps/*/tools/`,
`integrations/`, the workflows, the compose files, the fixtures and the docs. For every candidate the whole
repo was searched (code, compose, workflows, docs, scripts, tests, cron examples, installer) and the git history
was read.

**Result: nothing was certain enough to delete.** No `*.bak`/`*.orig`/`*_old` file, no empty file, no
experiments/spike/scratch directory with zero users, no unused workflow, no unreferenced compose file and no
fixture without a reader exist. Every script in `scripts/` is listed in `scripts/README.md` and most have a test.
The items below only *look* finished. They stay until the owner decides.

| Path | Why it looks dead | What uses it | Risk of removal | Recommended action |
|---|---|---|---|---|
| `scripts/spec-split.py` | One-time conversion of the monolithic SPEC into one file per section; the monolith no longer exists | `scripts/spec-rescue.py` (calls it), `tests/test_spec_tools.py`, `scripts/README.md` | Low, but breaks `spec-rescue.py` and its test | Remove together with `spec-rescue.py` once no old branch needs rescuing |
| `scripts/spec-rescue.py` | Carries SPEC sections of an old branch to the new layout; only useful for branches older than the split | `scripts/README.md`, `tests/test_spec_tools.py` | Low | Remove with `spec-split.py` after the last pre-split branch is merged or closed |
| `scripts/rename-codemod.py` | One-off codemod of the `mem0-*` to `eri-*` rename (SPEC 947) | `tests/test_old_service_names.py`, SPEC 947, `scripts/README.md` | Low; README says it is kept for pre-rename branches | Remove when no branch predates the rename |
| `scripts/migrate-agent-owner.py`, `scripts/migrate-projects-to-spaces.py`, `scripts/relabel-ownership.py`, `scripts/reconcile-connections.py` | Data migrations to a newer ownership/project model | SQL migration 0005 (agent owner), `packages/brain_core/scopes/spaces.py` and `eri-brain-api/spaces.py` (migrate-projects), `tests/test_relabel_ownership.py`, `docs/identity/agent-memory.md` | Medium: an installation that skipped the model change still needs them | Keep until the oldest supported install has migrated; then archive |
| `scripts/agentmemory-migrate.py` | The agentmemory gateway is retired (SPEC 810) | `integrations/eri-capture/tests/test_migrate.py`, `docs/agentmemory.md` | Medium: it is the exit path for old agentmemory data | Keep while `docs/agentmemory.md` promises the migration |
| `scripts/siyuan_to_wiki.py` | Import of SiYuan notebooks, a one-time move | `eri-brain-api/tests/test_siyuan_to_wiki.py`, `docs/operate/env/host-scripts-and-ci.md` | Low | Keep: it is a documented import for new users |
| `scripts/memory-chain-flatten.py`, `scripts/memory-factkey-restore.py`, `scripts/memory-doc-classify-dryrun.py`, `scripts/backfill-*.py` | Repairs for past memory-quality problems | `tests/test_memory_chain_scripts.py`, `tests/test_scripts_llm_config.py`, SPECs 256/280/827 | Low-medium | Keep: re-runnable repair tools with tests |
| `scripts/monica-avatar-proposal.py`, `scripts/photo-geo-backfill.py` | Single-purpose backfills | `brain-assist/assist/internal.py`, `docs/dev/good-first-issues.md` | Low | Keep: wired to the internal API |
| `scripts/public-launch.sh`, `scripts/public-launch-redact-texts.py` | Needed once, at the go-public step | `docs/dev/going-public.md`, `docs/dev/go-public-checklist.md`, `tests/test_infra_security.py`, `scripts/privacy-guard/commit-metadata.py` | Medium: the repo is in standby before going public | Remove only after the launch is done |
| `scripts/make-install-demo.py`, `scripts/readme-demo/`, `scripts/readme-gifs/` | Render the README GIFs | `docs/install/quickstart.md`, `README.md`, `docs/guide/eri-chat.md` | Low | Keep: they regenerate shipped assets |
| `eri-brain-ingest/eval/results/*` (14 files, incl. `autotag-old.json`, `distill-v6.json`, `classify-c3-not-shipped.json`) | Raw outputs of closed prompt experiments, mostly with no filename reference | SPECs 729, 730, 731, 827 cite the folder as the evidence ("results/ holds every raw answer, so the tables are recomputed without a model") | Medium: removes the evidence behind shipped prompt choices | Keep; if size matters, move to a release asset and leave a pointer |
| `eri-brain-ingest/eval/autotag_corpus.py`, `corpus_adversarial.py`, `classify_candidates.py` | Zero file-name mentions | Imported as modules by `autotag_eval.py`, `classify_eval.py`, `distill_eval.py` | High | Keep |
| `scripts/eval/cases/*.json` | Zero file-name mentions | Loaded by directory from `scripts/eval/run.py` (`CASES_DIR`) | High | Keep |
| `docs/design/assets/credential-handoff-spike/` | Throw-away spike code (Rust, Python, JS) | `docs/design/2026-11-16-credential-handoff.md` cites it as the reproducible method | Medium: the design section stops being reproducible | Keep, or squash the folder into one release asset |
| `integrations/hermes/`, `docs/examples/ops-broker/hermes-*` | Hermes is no longer part of the stack | `.github/workflows/tests.yml` runs the plugin tests, `scripts/precheck.py`, `brain-assist/tests/test_approvals.py` (reads the patches), README and AGENTS.md | Medium: documented optional add-on | Keep; decide if Hermes support is still a product promise |
| `brain-assist/scripts/import_hermes_skills.py`, `import_openwebui.py` | Importers from retired tools | `brain-assist/tests/test_skills_learned.py`, `brain-assist/assist/importers/owi.py` | Low-medium | Keep: onboarding imports for people coming from those tools |
| `docs/identity/agent-memory.md` | Marked "Retired 2026-12-01, kept for history"; no incoming link by file name | `scripts/migrate-agent-owner.py` mentions it | Low | Delete or fold into `docs/agentmemory.md` |
| `docs/adr/0010-light-cla-signed-by-pr-comment.md` | Superseded by ADR 0011; no incoming link | none | Low (ADRs keep history by convention) | Keep as history; add a link from ADR 0011 |
| `docs/install/test-da-zero.md` | No incoming link; a prompt to paste into an agent | none | Low | Link it from `docs/dev/testing-and-ci.md` or delete |
| `docs/design/2026-11-15-mac-build-infra-and-ci-capacity.md`, `2026-11-15-self-made-tools.md`, `2026-11-24-local-models-desktop-and-cli.md`, `2026-12-08-generic-repo-audit.md`, `2026-12-12-cassazione-tributaria-sources.md`, `2026-12-finance-research-open-source.md` | Design notes with no incoming link | none | Low | Keep as history (design docs are dated records); add them to a design index if one is wanted |
| `apps/brain-android/*/tools/move_strings_to_*.py` | One-off string migrations | SPECs 506-603 say they can be re-run after a rebase; `render_car_orbs.py` and `gen_parity_test.py` are referenced from the Kotlin sources they generate | Low | Keep until all Android branches are rebased; then drop the four `move_strings_*` |

## Checked and found live (no action)

- All workflows in `.github/workflows/`. `android-auto-play.yml` and `android-parity-shots.yml` have no file-name
  mention because they are `workflow_dispatch` only (the first is gated by `ERI_AUTO_PLAY_ENABLED`).
- All `docker-compose.*.yml` and `*.env.example` files, `noop-bridge/`, `matrix-login-proxy/`, `vdirsyncer/`,
  `weblate/`, `codegraph/`, `docs-index/`, `browser-agent/`, `code-docker-proxy/`.
- Fixtures with no file-name mention (`eri-brain-ingest/fixtures/table.pdf`, `apps/eri-cli/core/test/fixtures/docs-pack/*`,
  `integrations/portfolio-tracker/**/examples|fixtures/*`): all are read through their directory.
- Directories of retired services (vllm, delegate-proxy, llama-swap, the former project name): none exist in the repo.
