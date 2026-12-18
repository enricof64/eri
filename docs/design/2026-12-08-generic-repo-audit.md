# Is the repository generic, or shaped around its author? (audit of 2026-12-08)

Status: **audit, point in time (2026-12-08)**. The guard it asks for exists as `tests/test_no_people_in_defaults.py`; the findings are those of that day.

**Question.** ERI is going public for everybody. Is the code written for a stranger's install, or for one
person's server? Three checks, all read-only on production:

1. **Literals.** Real people, nicknames and host names in non-test source and in what the images ship.
2. **A guard** so the literals do not come back (`tests/test_no_people_in_defaults.py`).
3. **A stranger's install** on this server, in an isolated throwaway Compose project (see "Method").

## Result in one paragraph

The architecture is generic: people, tokens and scopes are a registry, models are any OpenAI-compatible endpoint,
connectors are one file each, and the install works from nothing. What was specific is small and was cleaned in
this change (a default wiki map naming a real user, example ids in scripts and comments). What remains specific
is mostly **history and language**: Italian comments and keyword lists, Italian SPEC file names, a former
repository handle, and runtime images that still carry the old defaults until the next image release.

## Method of the stranger install

- Clean checkout of this branch; Compose project `eri-stranger` (its own name, network, volumes and ports
  `28050`, `28767-28769`, `28790`, `28791` on 127.0.0.1); production (`second_brain`) was not touched and was
  verified running afterwards. The project name is forced by `COMPOSE_PROJECT_NAME`, which wins over the
  `name: second_brain` line of the Compose file (checked with a toy file first).
- No GPU, no real model: the CI's fake OpenAI-compatible endpoint (`.github/install-smoke/fake_llm.py`) on the
  project network, user `alice`, `./install.sh -y --pull` (the documented path, registry images `latest`).
- Torn down completely afterwards (containers, volumes, network, checkout).

**Outcome:** 22 s from nothing to a running stack (7 containers healthy), 27 migrations applied, smoke checks
green (dashboard, model, embeddings, memory write, search and delete as `alice`). The database dump of the fresh
install contained none of the owner's names or hosts.

**Not tested:** `--with-models` on CPU (multi-GB downloads), `--profile full`, `--lan`, arm64 and macOS,
the interactive prompts, a real model, the apps, voice, WhatsApp, any connector, upgrade from an older version.

## Findings, in priority order

### P1: fix before launch

1. **The published images still carry the old defaults.** The stranger install used `latest`; the runtime
   images contained `knowledge_wiki.py` with a default map naming a real user (`personal:<user>/projects`), the
   scripts with that user as the default, and the old example ids in comments. This change fixes the source, but
   a stranger gets the fix only with the next image release. Release (or at least rebuild) before going public.
2. **A former repository handle that contains the owner's full name is in the code and in a test**
   (`brain-assist/assist/hub/catalog.py` `LEGACY_REPOS`, and `brain-assist/tests/test_hub_api.py`). It maps the
   hub's old name to the official one, so existing installs that recorded hub installs under the old name keep
   being treated as official. It cannot simply be deleted: first rewrite the stored `repo` of those rows to the
   new name (a migration), then drop the entry and adjust the test. **Left as is: needs the owner's decision.**
3. **The Git history.** The privacy guard checks added lines; the history still has the owner's personal e-mail
   as author in 15 commits. Options (rewrite authors with a mailmap, a fresh root commit, or accept) are the
   owner's decision and are described in the go-public checklist.

### P2: visible to a stranger, not blocking

4. **Runtime images ship things they do not run.** `mem0-ingest` contains the whole `scripts/` folder
   (eval, demo and perf scripts), and several images contain `test_*.py` files from `packages/brain_core/`
   (one with a LAN address as a test value). Harmless but untidy and a little heavier; a Docker `COPY` filter
   or `.dockerignore` rules would fix it.
5. **Fixed host ports.** The essential profile publishes `8767`, `8768`, `8769`, `8790`, `8791` (all on
   127.0.0.1 by default, good). A stranger who already uses one of them gets `port is already allocated` at
   `up` time. The installer explains it well (it names `SB_HOOKS_PUBLISH 8791` and `SB_BRAIN_ASSIST_PORT`), but
   one variable that shifts the whole block (`SB_PORT_BASE`) would remove the case. Also, the final
   "Open http://localhost:8769" line ignores a changed port.
6. **Italian in the code.** About 84 comment lines in about 8 Python files are Italian
   (`packages/brain_core/auth/actor.py`, `retrieval/timeframe.py`, `eri-rag-api/server.py`, `mem0-mcp/server.py`,
   the Hermes integration...). The language check covers Markdown, not code comments. Keyword lists for
   classification (`brain-assist/assist/tools/packs.py`, `onboarding/importer.py`, `retrieval/timeframe.py`) are
   Italian or Italian and French: that is intended multilingual matching, but each list should be a per-language
   table, so a contributor can add Spanish or German without touching logic.
7. **Italian SPEC.** 18 SPEC file names are Italian slugs (for example `0000-decisioni-gia-prese-...`) and about 50
   SPEC files contain Italian words; the language check allow-list covers `0000`-`0016` as history. A
   contributor reading the SPEC meets Italian. Translate the allow-listed files, or state in `docs/ARCHITECTURE-FAQ.md`
   that they are historical.
8. **`SB_TAG=latest` moves under you.** The installer warns and points to `install/upgrade.sh`; for a stranger
   the first-run message could pin the current release automatically.

### P3: polish

9. The former default notebook names were replaced in docs and examples by `Notes` and `Home`. The compatibility
   names of the project's former name (an agent scope, a job alias, a family of environment variables and a
   database table; see `docs/history/rename.md`) are **kept on purpose**: production still uses them and each has
   a documented fallback. Retire them in a dedicated migration, not in a clean-up.
10. The nickname table in `Contacts.kt` contains the owner's first name with two nicknames, as one of about thirty
    common Italian and French given-name groups. It is a generic mechanism (matching a spoken name to a contact),
    not a person; kept.
11. The CODEOWNERS file and the repository URLs (`enricof64/eri`) are the project's real owner and address;
    that is correct for the public repository.

## What this change does

- `KNOWLEDGE_WIKI_MAP` defaults to empty (a deployment names its wikis; production sets it explicitly, so nothing
  changes there); project docs without a `Projects` entry answer a clear 422. Docs and test updated.
- Script defaults (`rag_modes.py`, `memory-doc-classify-dryrun.py`, `siyuan_to_wiki.py`) use `alice` and
  example notebook names; `rag_modes.py` reads `EVAL_USERS`.
- Comments with a real account id now use `alice` and `example.org`.
- `tests/test_no_people_in_defaults.py`: fails when a literal user or space id other than a neutral example
  appears as a default in non-test source (structural, so it needs no list of names); an optional
  `PEOPLE_GUARD_NAMES` environment variable (kept outside the repository) adds whole-word names for one machine.
- `CONTRIBUTING.md` got a "Repository map" (every top-level folder, one line); `scripts/changelog.py` and a generated
  `CHANGELOG.md` (releases from `v1.1.0`; the GitHub release notes are install instructions only, so the
  changelog is built from the commit subjects of the merged PRs).

## Not done, on purpose

- No service was moved into subfolders: it would break image paths, CI and Compose for no gain before launch.
- The `mem0-*` folder names (a third-party brand) should be renamed together with the memory-layer work, not now.
