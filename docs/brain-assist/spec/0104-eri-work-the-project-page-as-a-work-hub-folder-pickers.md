## 104. ERI Work: the project page as a work hub, folder pickers, forge relations, architecture fix (2026-10-27, branch `fix/work-project-page`)

### 104.1 «Architettura» said «non disponibile» for any real repository

`graph.call` formatted the MCP answer with the model-sized cap of tool results (`MCP_RESULT_MAX_CHARS`,
default 4000) and appended `… (truncated, N more characters)`. The `architecture_diagram` JSON of a real repo
is larger (services ~8.7k chars, files ~4.1k), so `json.loads` failed and `_architecture` answered
`reason: unavailable`; the app showed `work_arch_unavailable`. Only small layers (modules) worked.
Fix: `format_result(res, cap=None)` takes an explicit cap and `graph.call(..., max_chars=)` passes it; the two
JSON readers (`work_hub._architecture`, the `code_architecture` tool) use `graph.JSON_MAX_CHARS` (2 000 000).
Text answers meant for a model keep the default cap.

### 104.2 Forge relations (§63 extended)

`forge_view.summary` (space connection, read-only, same cache/ETag/rate-limit rules) adds:

- `repo.fork`, `repo.forks_count`, `repo.stars`, `repo.parent {full_name, url, default_branch}`;
- `commits`: the last 5 commits of the default branch `{sha, short, message (first line), author, date, url}`;
- `forks`: up to 10 known forks `{full_name, url, owner, default_branch, updated_at}`;
- `upstream` when the repo is a fork: the parent, and on GitHub `ahead_by / behind_by / status` from
  `compare/{parent_default}...{owner}:{default}`. Each part fails alone in `errors` (`commits`, `forks`,
  `upstream`).

### 104.3 Folder pickers (§62 extended)

`GET /v1/app/spaces/{sid}/projects/{pid}/links/browse?kind=nextcloud_folder|note_folder&path=` — same guards
as `links/check` (in the space, project readable, the SPACE's Nextcloud account only, never the person's):
`{kind, path, parent, ok, reason?, folders: [{name, path, notes?}]}`. Nextcloud: the subfolders of `path`
(WebDAV PROPFIND depth 1; root `/`). ERI Note: the Notes categories directly under `path` (root `""`) with the
number of notes in each (subfolders included). `reason`: `not_configured`, `not_found`, `provider_error`; at
most 500 folders. The app's «Collega una cartella» is now a browser (navigate, «Su», pick), with «Crea qui» for
a new ERI Note folder and «Scrivi il percorso» as the manual fallback; linking still goes through
`links/check` + `POST …/links`.

### 104.4 The hub (§61.3 extended) and «Panoramica»

New hub section `architecture`: the services diagram's summary `{available, reason?, repo, stats,
generated_at, source, fallback?}` — never the diagram itself; it fails alone like every section.
«Panoramica» now shows: status and description with open tickets by status category, the primary repository
(default branch, CI, fork/upstream, last commits, open PRs with CI), recent ERI Code sessions (code permission
only), linked Nextcloud / ERI Note folders, the architecture summary, decisions and activity. «Codice» adds the
fork/upstream line, known forks, last commits and branches next to the local forks of §86.

### 104.5 Tests

brain-assist: `test_work_hub.py` (browse for both kinds, refusals, no person's account, hub `architecture`,
the >4000-char diagram regression), `test_forge_view.py` (fork/parent/commits/forks/compare on GitHub and
Forgejo, a failing compare). Android: model decoding and the picker/fork helpers in `core:network` tests.

