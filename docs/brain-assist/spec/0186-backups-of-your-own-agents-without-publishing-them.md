## 186. Backups of your own agents, without publishing them (2026-11-08, branch `feat/agents-backup`)

The owner's request: «my personal agents cannot be backed up; I do not want to put them in the hub and publish them». An agent made in the Studio, or installed from the hub and then edited, must never be lost. It must also never leave the person's control unless they choose «Pubblica nell'hub». Code: `assist/agents/backup.py` (bundle, trash view, Nextcloud copy), `assist/hub/merge.py` (three-way merge, pure), `assist/hub/update.py` (update from the hub), `assist/agents/store.py` migration 6; web `js/chat/studio.js` (pure helpers) and `js/chat/studio-ui.js`.

### 186.1 What already protected agents, and the gaps

- **Server copy.** On an install whose data folder is inside the operator's nightly off-site backup, `agents.sqlite` (with its versions) is already covered. That covers the server being lost. It does not cover a deleted agent, an export to another install, or a person who wants a copy of their own.
- **Versions** (§17.7). Every create, edit, import, duplicate and restore is a version (the last 30). Deleting an agent dropped its versions too, so a deletion was final.
- **Export/import** (§17.7). One agent at a time, as a preset. There was no «all my agents» file and no conflict handling: an import always created a new agent.
- **Hub link** (§42.12.4). `hub_ref`, `hub_sha256` and `hub_base` are recorded. The catalogue showed «Aggiornamento disponibile», but no update existed. The hub base could also be pruned after 30 edits.

### 186.2 The bundle file

`GET /v1/agents/export?owner=&ids=` returns the agents of `owner` that the caller may edit (default: the caller, or a shared account it belongs to), in its space, archived ones too. `ids` (comma separated) narrows the list. The web saves the result as `eri-agents-<date>.json`.

```json
{"format": "eri.agents-bundle", "version": 1, "exported_at": "2026-11-08T10:00:00Z",
 "agents": [{"id": "<agent id>", "archived": false,
             "preset": {"name": "…", "emoji": "…", "color": "#…", "description": "…", "visibility": "private",
                        "model": null, "tools": ["web_search", "mcp__chef__*"], "starters": [], "instructions": "…",
                        "knowledge": [], "summary": "…", "keywords": [], "lang": "it", "i18n": {}},
             "origin": null,
             "relink": {"servers": ["chef"], "knowledge": 0}}]}
```

- `preset` is exactly the §17.7 / §17.8 preset, so one entry is also a valid preset file.
- `origin` is present for an agent installed from a preset or the hub: `{source_key, hub_ref, hub_version, hub_sha256, base}`. `base` is the installed snapshot, so the three-way update of §186.4 keeps working after a restore on another install.
- **Never in the file**: owner, user ids, dates of use, per-person state, the consent record, or any secret. An agent holds tool names, never credentials.
- **Placeholders to re-link.** `relink.servers` names, by slug, the tool servers the agent uses. Its patterns (`mcp__<slug>__*`, `oapi__<slug>__*`) stay in the agent and work again once a server with that slug is connected on the importing install. `relink.knowledge` counts its reference documents, whose ids belong to the install they came from.
- **Versioning**: a reader accepts `version` ≤ its own and refuses a newer one with 422 `agents.bundle_version`. A new version may add keys; readers ignore keys they do not know.

### 186.3 Import with conflicts, and the trash

`POST /v1/agents/import/bundle {bundle, owner?, on_conflict = copy|overwrite|skip, decisions?: {"<index>": mode}, dry_run}`

- `bundle` may be a bundle, one preset, or a list of presets.
- Limits: 2 MB, 200 agents. Errors: 413 `agents.bundle_too_big`; 422 `agents.bundle_invalid`, `agents.bundle_empty`, `agents.bundle_mode`, `agents.bundle_version`.
- **Conflict** = an agent of the owner with the same id (a restore on the same install), else the same `origin.source_key`, else the same name (case-insensitive).
- `dry_run` returns one row per entry: `{index, name, action: create|copy|overwrite|skip|error, target, agent_id, unmapped_tools, missing_servers, knowledge, error}`, plus `counts`. Nothing is written.
- One entry's error (no name, a bad colour…) never stops the others.
- **Copy**: a new agent, under a free name (`Cook (2)`).
- **Overwrite**: the existing agent, which keeps its id, links and visibility. The previous state stays in its versions (note `import (overwrite)`).
- **New agents are always private.** An import never publishes, and an overwrite never changes visibility. Each entry is validated with the caller's rights as in §17.7: literal tools it lacks go to `unmapped_tools`, and a model it may not use falls back to the default.
- The hub link travels with the agent. A created agent gets back its `source_key` (if the owner has no other agent with it), `hub_ref` and `hub_sha256`. When the file has the base, the base is stored as a version and becomes `hub_base`.
- `POST /v1/agents/import` (one preset) answers 422 `agents.preset_is_bundle` to a bundle.

**Trash** (`agent_trash`, migration 6)

- `DELETE /v1/agents/{id}` moves the agent to the trash and answers `{deleted, trash: true}`.
- The trash keeps the agent's row and its versions. The per-person gallery rows are dropped.
- `GET /v1/agents/trash` lists the trashed agents the caller could edit, so members see a shared account's trash: `{id, owner, name, emoji, color, description, deleted_at, deleted_by, purge_at}`.
- `POST /v1/agents/trash/{id}/restore` brings the agent back with **the same id**. Bound conversations find it again, and the restore is recorded as a version. 409 `agents.trash_conflict` if the id is taken; if its `source_key` was installed again meanwhile, the restored copy drops the key.
- `DELETE /v1/agents/trash/{id}` deletes the agent forever.
- Entries older than 30 days (`TRASH_DAYS`) are deleted for good. This happens when the trash is listed and in the nightly job.

**The hub base is never pruned.** Pruning (last 30 versions) skips the version `hub_base` points at.

### 186.4 Agents from the hub: a local copy, updated three ways

Installing from the hub or a packaged preset already creates a private agent of the person's own, which they edit freely (§42.12). `hub_ref` keeps where it came from.

- `GET /v1/agents/{id}/hub-update` (editors only) returns `{available, ignored, can_merge, hub, verified, current: {version, sha256}, latest: {version, sha256, commit}, changes: [{field, hub, mine, conflict}], conflicts, new_tools: [{tool, group, available, needs_approval}], wants_all_tools, removed_tools}`.
- The latest version is resolved from `hub_ref`: `bundled/<id>` is the packaged preset; `<where>/<id>[@commit]` uses the configured hub whose repository or host is `<where>`. If that hub is no longer configured: 404 `hub.not_found`. An agent with no `hub_ref`: 422 `agents.not_from_hub`.
- The hub's version is normalised as an install would be, for the same caller and in the agent's language.
- `POST /v1/agents/{id}/hub-update {mode, sha256, commit?, accept_tools?, confirm_unverified}`. `sha256` must be the preview's `latest.sha256` (409 `agents.hub_changed`); an unknown mode is a 422 `agents.update_mode`.
  - `merge` («Aggiorna mantenendo le mie modifiche») runs `merge.merge(base, hub, mine)`:
    - per field: unchanged by me → the hub's; unchanged in the hub → mine; both changed alike → that value; both changed differently → **mine**, listed in `conflicts`;
    - instructions: a line-level three-way merge first, so edits in different places of the text both apply; changes to the same lines are a conflict;
    - starters, keywords and knowledge merge as sets;
    - tools: what the hub removed is removed; what it **adds** is enabled only when it is in `accept_tools`. Tools declined at install are never offered again. A hub version asking for «every tool» never widens the agent;
    - needs the base (409 `agents.hub_no_base`).
  - `replace` («Sostituisci») takes the hub's version. Tools: what was consented before and the hub still has, plus `accept_tools`. My edits stay in the versions.
  - `ignore` («Ignora») stores `meta.hub_ignored = sha256`. The catalogue stops offering that version (`hub.ignored` in the agent view) until a newer one appears. 409 `agents.up_to_date` for merge/replace when there is nothing new.
- **Accepted new tools** follow the install's rules: `accept_tools` must be among the offered tools (422 `hub.consent_unknown`). On an unverified hub, the confirmation is needed and writing tools need `HUB_ALLOW_UNVERIFIED_WRITES`.
- An update **never changes visibility**.
- After merge or replace:
  - the hub's new version is stored as a version (note `hub <version>`) and becomes the new `hub_base`;
  - the result is the next version (note `hub update (merge|replace)`);
  - `hub_ref`, `hub_version` and `hub_sha256` move to the new version, and `meta.consent` records the tools and the declined ones.

### 186.5 Automatic copy in the person's own Nextcloud

Only through the existing per-person Nextcloud connector (`docstores.nextcloud_conf`, the same one «Condividi con ERI» uses). Nothing new is configured, and nothing goes to the operator's storage.

- `GET /v1/agents/backup` returns `{enabled, folder (default ERI/Backup), file: eri-agents.json, nextcloud, last_at, last_status, last_path}`.
- `PUT /v1/agents/backup {enabled?, folder?}`: 409 `agents.backup_no_nextcloud` when the person has no Nextcloud; 422 `agents.backup_folder` for a folder name with `..` or control characters.
- `POST /v1/agents/backup/run` writes now: 502 `agents.backup_failed` if Nextcloud refuses.
- Job `agents-backup` (`POST /v1/internal/jobs/agents-backup` from the host cron, e.g. nightly; params `users`, `force`, `dry_run`):
  - for each person who turned the copy on, writes their personal-space agents as one bundle to `<folder>/eri-agents.json`, only when the content changed (`last_sha`);
  - missing folders are created; the file is replaced, and Nextcloud keeps the earlier copies in its file versions;
  - also expires the trash.
- Statuses: `ok`, `unchanged`, `no_nextcloud`, `error`.
- Shared accounts' agents are not copied here: they are in the members' «Esporta tutti».

**Operator step on an existing install**: add the job to the host cron (for example `30 3 * * *`, `POST /v1/internal/jobs/agents-backup`). Without it, the copy runs only from «Copia adesso».

### 186.6 Web Studio (it/en)

- **Agenti tab**:
  - «Esporta tutti» (the bundle);
  - «Importa» takes a bundle, a preset or a list. A single preset with nothing to decide is installed directly in the person's language (§17.8), as before. Otherwise a dialog lists each entry: «Nuovo», «Esiste già: X» with Crea una copia / Sostituisci il mio / Salta, errors, tools not available, servers to re-link and document references;
  - «Backup dei tuoi agenti»: what protects them, the Nextcloud copy (switch, folder, «Copia adesso», last result) or how to connect Nextcloud;
  - «Cestino» (Ripristina, Elimina per sempre).
- **Catalogo**: an installed item with a newer hub version shows «Aggiorna…». The dialog shows each changed field (changed in the hub / by you / by both: merged / conflict: yours stays), the new tools as checkboxes (off by default), the removed tools, and the three buttons.
- Deleting an agent says it goes to the trash.
- Android (ERI Chat) is unchanged: its per-agent export/import and versions keep working. A bundle file picked in its import is refused with `agents.preset_is_bundle`. The trash, the bundle and the update dialog come later.

### 186.7 Never published

- No endpoint here publishes.
- Export is a download to the person's device or a file in their own Nextcloud.
- Imports and updates are private and keep visibility.
- The only way an agent reaches other people is still an explicit choice: `visibility: everyone` on this install (§17.1), or «Pubblica nell'hub» when that exists (§42.12, «Le mie aggiunte»).

### 186.8 Tests

- brain-assist `tests/test_agents_backup.py`:
  - the bundle's content (no owner, user ids or consent), archived agents included, `ids`;
  - dry run versus apply, the decisions, free names, a bad entry not stopping the others, validation codes;
  - privacy on import and overwrite;
  - the trash: restore with the same id and its versions, other people, shared accounts, expiry, purge;
  - the hub base surviving pruning;
  - the Nextcloud copy: written, unchanged, «Copia adesso», no Nextcloud;
  - the pure merge: fields, lists, text, consent, declined tools; replace;
  - the API update from a hub index: merge keeping the edit, the new tool only when ticked, versions and the new base, ignore, replace, a wrong sha, an agent not from a hub;
  - the bundle keeping the hub link and base across a delete and re-import.
- Dashboard `tests/studio.test.mjs`: `parseImport`, `bundleFileName`, `importDecisions`, `importCounts`, `updateChanges`, and an ignored version not offered as an update.

