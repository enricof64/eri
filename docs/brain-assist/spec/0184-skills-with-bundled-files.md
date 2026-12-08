## 184. Skills with bundled files (2026-11-08, branch `feat/skill-files`)

An Agent Skills folder often holds more than `SKILL.md`: references the text tells the agent to read, JSON schemas, templates, small validators. Until now ERI kept only the `SKILL.md` (§42.7, §42.10), so a skill such as a security-audit guide that says «read HUNTING.md, validate with `validate-findings.cjs`» lost half of itself. Now a skill may **bundle text files**, kept as **data**. This changes the «only the SKILL.md is downloaded» rule of §42.7 and the «the scripts and references a skill bundles are not there» limit of §42.10, for single imports from GitHub.

### 184.1 What a bundled file is

- **Text only**: UTF-8 without NUL bytes, with a text extension (`md`, `txt`, `json`, `yaml`, `toml`, `csv`, `xml`, `html`, `js`/`cjs`/`mjs`/`ts`, `py`, `sh`, `sql`, templates…) or a known name without one (`LICENSE`, `Makefile`…). Images, archives and other binaries are skipped.
- **Safe relative paths** (`assist/skills/files.py`, `safe_path`): `/`-separated, at most 5 parts and 200 characters, each part `[A-Za-z0-9_][A-Za-z0-9._-]*` (so no `..`, no hidden file or folder, no absolute path, no backslash), never `node_modules/` or `__pycache__/`, never the top-level `SKILL.md`.
- **Limits** (env): `SKILLS_FILES_MAX` (128) files per skill, `SKILLS_FILE_MAX_BYTES` (1 MiB) each, `SKILLS_FILES_MAX_BYTES` (5 MiB) together (raised 2026-12-08, §184.9: a real design skill is 88 files and 3.8 MB). Applied in path order, so the same folder always keeps the same files.
- **Never run by ERI.** Nothing in brain-assist executes a file. A file is untrusted text, like the skill body: when ERI reads one in chat it arrives inside `wrap_untrusted` (§39). In ERI Code a script among them is just a file in the agent's folder: it runs only if the agent runs it, inside the session's sandbox, under the session's policy (§25), with no new privileges.

### 184.2 Import from GitHub

`importer.fetch` (preview, import, «Controlla aggiornamenti»):

- **Finding the skill.** If none of `plan`'s candidates has a `SKILL.md` (a repository whose one skill lives at `skills/<name>/SKILL.md` under a different name than the repository), the tree is listed (`collection.discover`). Exactly one `SKILL.md` → that one. Several → 422 `skills.import_many` (use «Importa una raccolta» or the folder URL). A listing that fails → the old 404.
- **The files.** For a `SKILL.md` on `raw.githubusercontent.com`, the folder is listed recursively at the ref's current commit (GitHub API: one call for the commit, one for the tree). Each text blob in the limits is downloaded from that commit through the `read_url` SSRF guard. Symlinks (mode `120000`), submodules, binaries, unsafe paths and files over a limit are not downloaded; they are reported in `files_skipped: [{path, reason}]`, with reasons `not_text`, `symlink`, `submodule`, `path`, `too_large`, `too_many`, `total`, `binary` and `not_found`. Hidden files are left out silently. Any other URL (a raw file outside GitHub) brings no files.
- **Best effort.** If the folder cannot be listed (rate limit, a private repository without `SKILLS_GITHUB_TOKEN`), the skill imports as text only, with the note `files_unavailable`.
- **Preview fields** (added): `files: [{path, content, sha256, bytes}]`, `files_skipped`, `files_sha256` (`files.digest`, the sha256 of the sorted `path\0sha256` lines; `null` with no files), `files_bytes`, `files_commit`. Notes: `files_bundled` (replaces `scripts_ignored` when files come along), `files_skipped`, `files_unavailable`.
- **Import** `POST /v1/skills/import`: new `files_sha256`, the digest the person reviewed.
  - Omitted (older clients): text only, as before; the folder is not even listed.
  - Given: the server fetches again. A different digest → 409 `skills.import_changed`. The same → the files are stored. `""` means «reviewed: no files».
- **Update** `POST /v1/skills/{id}/update`.
  - The check adds `current_files_sha256` and `files_changed`. `changed` is true when the text **or** the files changed. A failed listing never counts as «files gone».
  - With `apply`: `files_sha256` given → the same check, then the stored files are replaced (`""` clears them). Omitted → the stored files are kept.
- Collections of plain GitHub repositories (§42.8) are unchanged: text only. Hub installs: §184.9.

### 184.3 Store and API

- SQLite migration 7: `skill_files (skill_id, path, content, sha256, bytes, PRIMARY KEY (skill_id, path))`. It only adds a table: existing skills have no files.
- `skills.set_files(sid, files)` replaces a skill's files in one transaction. It applies `files.check`, the same limits and paths, whoever calls it, and returns the refused ones.
- Deleting a skill deletes its files. The export zip (`/v1/skills/export`) writes them next to each `SKILL.md`. Built-ins have none.
- `GET /v1/skills/{id}` adds `files: [{path, bytes, sha256}]` and `files_sha256`. The listing (`GET /v1/skills`) is unchanged.
- `GET /v1/skills/{id}/file?path=` returns `{path, content, bytes}` as JSON text, for whoever sees the skill. A file that does not exist or an unsafe path → 404 `skills.file_not_found`. Another person's skill → 404 `skills.not_found`. nginx forwards `skills/<id>/file`.

### 184.4 ERI (chat)

- The body stays what the prompt and `load_skill(id)` use; nothing in the system prompt changes.
- The result of `load_skill(id)` ends with one line naming the bundled files (at most 64 paths), saying they are data and that `load_skill(id, file=<path>)` reads one when the skill's text needs it.
- `load_skill` gains the optional `file` parameter. It needs the skill's exact id, cuts the file at `SKILLS_MAX_CHARS` and wraps it with `wrap_untrusted`.
- The tool's schema is fixed, so the tool block is the same for every person and every turn (§42.2). Its `max_chars` is now body + 6000.

### 184.5 ERI Code: inline in the request, written next to SKILL.md

- **The request.** `skills.for_code` adds `files: [{path, content}]` to each non-built-in skill that has any. In total at most `CODE_MAX_FILES_BYTES` (8 MiB) per session; past it, a skill goes without its files (its text still goes).
  - Why inline rather than a fetch-by-id endpoint: the skills are a **snapshot written once at creation** (§42.10), the runner stays a pure executor with no credentials or route back to brain-assist, and the payload is bounded (2 MB of bodies + 8 MiB of files, on the internal network).
- **The runner.** `SkillSpec.files: [SkillFile{path (pattern, ≤ 200), content (≤ 512 Ki chars)}]`, at most 64; older brain-assist sends none.
- **Writing.** `sessions.write_skills` writes each file to `<agent dir>/eri-skills/<id>/<path>`:
  - `skill_file_path` checks the path again: same rules, and the real path of the parent must stay inside the skill folder, so no symlink is followed.
  - The file is opened with `O_EXCL | O_NOFOLLOW`, mode `0644` (never executable).
  - Limits: per skill 64 files, 512 KiB each and 2 MiB together; per session 16 MiB.
- **What the agent sees.**
  - The `SKILL.md` header gets one more line: the skill bundles N files in its folder, paths in the text are relative to it, they are the user's data, and a script among them runs only as any file of the session would.
  - `INDEX.md` adds «(N bundled files)».
  - The agent reads them with `read`, from `~/.pi/agent/eri-skills/<id>/`.

### 184.6 UI

- Web (Studio → Skill).
  - The import preview and the update check show «File allegati»: count, size, one collapsible entry per file with its full text for review, and «Non presi» with the reason of each.
  - A stored skill's page lists its files; «Mostra» reads one (`/file`). Everything is plain text in a `<pre>`.
  - The import sends `files_sha256` (`skills.js` `reviewedFiles`: the previewed digest; `""` when there are none; `null` when the folder could not be listed).
  - Strings in it/en (`tab.chat.studio.sk.files.*`, `…imp.note_files*`).
- Android: unchanged.

### 184.7 Example: Cloudflare's `security-audit` skill (MIT)

`github.com/cloudflare/security-audit-skill` keeps its skill at `skills/security-audit/`: `SKILL.md` (22 KB), 14 reference `.md` files, `report-schema.json`, two Node validators (`validate-findings.cjs`, `validate-coverage-ledger.cjs`) and their tests, about 340 KB. That is 19 files, all within the limits. It is installed like any other skill:

1. Studio → Skill → «Importa da URL».
2. Paste `https://github.com/cloudflare/security-audit-skill` (the single skill is found under `skills/`) and press «Anteprima».
3. Check the licence (MIT), the text and the 19 files.
4. Mode «Su richiesta», «Attivala subito», then «Aggiungi skill».
5. On the skill: «Per» = ERI Code (or both).

In an ERI Code session the agent finds it listed and reads `HUNTING.md`, `report-schema.json`… from its folder. The validators run with `node <path>` inside the sandbox, if the session's image has Node.

### 184.8 Tests

- brain-assist `tests/test_skills_files.py`:
  - discovery of the one skill and the files in the preview, with the skip reasons; never downloaded: images, links, big and hidden files;
  - import with reviewed files; 409 when they changed; text only without a digest;
  - `/file` with traversal and unsafe paths (404) and another person (404); the export zip; delete;
  - `load_skill` listing the files and reading one as wrapped data;
  - `for_code` carrying the files; update detecting a new file and applying it;
  - the store refusing traversal, absolute, hidden, `SKILL.md`, oversized, over-total and binary files; `safe_path` and `digest`.
- code-runner `tests/test_skills.py`:
  - files written next to `SKILL.md` with mode 0644, unsafe and oversized ones dropped, `SKILL.md` not overwritten, the header and `INDEX.md` notes;
  - `skill_file_path` refusing traversal, hidden, too deep and a symlinked parent;
  - `SkillSpec` validation.
- Dashboard `tests/skills.test.mjs`: the size format, the summary, the reasons, `reviewedFiles`, and the it/en strings. The §169 allowlist test covers `skills/<id>/file`.

### 184.9 Whole folders from the hub, scripts behind a confirmation (2026-12-08)

The hub (§42.9) keeps third-party skills **verbatim**: the upstream folder byte for byte, with the hub's own `meta.json` listing every file with `path`, `bytes`, `sha256`, and the index flagging `has_scripts` and `bundle: {files, bytes}`. Installing one now copies the whole folder.

- **Review** (`POST /v1/skills/collection/preview`): a hub skill with more than its SKILL text gets `folder: {count, bytes, has_scripts, scripts[≤30], files_sha256, refused[], error}` and, when it holds scripts, the note `contains_scripts`. The list comes from the skill's `meta.json` (same commit as the index; its `id` must be the skill's). No file of the folder is downloaded by a review. `files.plan` applies `safe_path`, text-only and the limits to the list; unsafe paths, binaries and symlink-like entries are `refused`, never fetched.
- **Install** (`POST /v1/skills/collection`): each item takes `files_sha256` (the digest reviewed; omitted = the text only, as before) and `scripts_ok` (the person confirmed the scripts). The server re-reads the list, the digest must match (409 `skills.import_changed`), every file is fetched at the reviewed commit and its **bytes must match the listed sha256 and size** (`skills.files_hash_mismatch`), and one bad file refuses the whole skill. The import answer says `files`, `has_scripts`, `scripts_ok` per skill. Nothing is executed on import.
- **Scripts.** A script is a file with a script suffix (`files.SCRIPT_SUFFIXES`, the hub's list) or anywhere under `scripts/`. Migration 9: `skills.scripts_ok` (default 0); skills that already had files keep running them (set to 1 once).
  - **Chat never sees a script**: not in the file line of `load_skill`, not readable with `file=`.
  - **ERI Code and QuERI** (the sessions that have a shell; `for_code`) get a skill's scripts only while `scripts_ok` is on; texts and data go regardless of it.
  - `POST /v1/skills/{id}/scripts {enabled}` is the confirmation (or its withdrawal); 422 `skills.no_scripts` for a skill without scripts. `GET /v1/skills/{id}` adds `has_scripts`, `scripts_ok` and `script` per file.
  - An update that changes the files (§184.2) turns `scripts_ok` off again.
- **Per surface**: the existing `target` (chat | code | both, §42.11) still decides where a skill is active; the scripts rule above is on top of it.
- **The web Studio screens (2026-12-08)**: in a collection review each skill with a folder shows its file summary, a `contains_scripts` badge, the scripts it ships and a box «Allow its scripts in ERI Code and QuERI» (off by default, only ticks with the skill). The install sends the reviewed `files_sha256` and, only for ticked boxes, `scripts_ok`. In a skill's page, «Scripts» has the «Allow scripts» switch (`POST /v1/skills/{id}/scripts`, with a confirmation when turning on) and says that scripts run only in ERI Code and QuERI, never in chat, and that an update that changes the files turns it off again. Where it sits: the existing `target` select (ERI / ERI Code / both). Server side there is one Code path (`for_code`), so QuERI gets what ERI Code gets; the QuERI client itself is not in this repository, so that is the server's contract and was not exercised end to end.
- **Still to do**: the same switch in the native Studio list (Android/iOS/desktop; importing and the skill page stay on the web there, as for every skill) and the same for plain GitHub collections.
