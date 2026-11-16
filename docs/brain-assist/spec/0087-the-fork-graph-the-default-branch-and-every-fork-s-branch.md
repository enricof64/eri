## 87. The fork graph: the default branch and every fork's branch, in lanes, on the Lavoro project page (2026-10-18, branch `feat/code-forks-graph`)

Builds on §86. Modules: code-runner `forkgraph.py` (new), `api.py`; brain-assist `code/forks.py`, `work_hub.py`;
dashboard `js/chat/fork-graph.js` (new), `tabs/progetti.js`, `tabs/chat.js`, `chat/code-ui.js`, `work/api.js`, nginx;
Android `core:model` (`ForkGraph*`), `core:network` (`WorkApi.forksGraph`), `androidApp` (Lavoro «Codice»). No new
dependency: the layout is ours (Git Graph's licence is not an OSI one, the GitLens Commit Graph is a paid feature,
@gitgraph/js is archived and does not lay out a real history).

### 87.1 Data and layout (code-runner)

`POST /forks/graph {project, include?: [active|merged|abandoned] (default active+abandoned), limit? (10–2000, default
300), days?, prs?}` returns `{project, default_branch, lanes, limit, truncated, include, counts, forks: [... §86 fields,
stacked_on, colour], rows: [...]}`.

- **Window**: `git log --topo-order -n <limit> [--since]` over the default branch (`origin/<default>`) and the heads of
  the forks in the chosen states; more history = a larger `limit` («Carica commit più vecchi», +300 up to 2000).
- **Rows** (children before parents): `{sha, short, parents, author, time, subject, colour, lane, segs, labels, wip,
  changes}`. A dirty fork gets a `wip:<folder>` row above its head («Modifiche non salvate (n)»).
- **Layout on the server**, one algorithm for every client: lanes are stable (never renumbered, a free lane is
  reused); a commit sits in the first lane waiting for it, the others merge into it; its first parent continues in
  its lane, and when another lane already waits for that parent the two join in the LOWER lane (the main line keeps
  lane 0, a merged branch converges into it); the other parents take the lane waiting for them or a free one. Per row,
  `segs = [[x1, y1, x2, y2, colour]]` with `x` a lane and `y` 0 (top), 1 (node), 2 (bottom): rows are drawn
  independently (a virtual list works).
- **Colours** follow branches: first parents from each head (the default branch first), the chains reachable only
  through a merge get their own colour.
- **Labels**: the default branch, and each fork's branch with its folder, state, PR, dirty flag and `stacked_on`.
- **Fork built on fork**: among the forks that are not merged (and not in the default branch), a fork whose tip
  contains another one's tip is `stacked_on` it — the closest one (most commits past the default branch). One
  ancestry check per pair of open forks only (merged ones, squash-merged included, are never parents).

`POST /forks/commit {project, sha (hex, 7–40)}` returns `{sha, parents, author, time, message (≤ 8000), files: [{path,
added, removed, status A|D|M|T}] (≤ 500, against the first parent, renames as delete + add), files_total}`; an
unknown commit is `404 commit.not_found`.

### 87.2 API (brain-assist)

| Route | Who |
|---|---|
| `GET /v1/code/forks/graph?project=&include=active,merged&limit=&days=` | as `GET /v1/code/forks` (§86.4) |
| `GET /v1/code/forks/commit?project=&sha=` | same |
| `GET /v1/app/spaces/{sid}/projects/{pid}/forks/graph?include=&limit=&days=` | Lavoro, code permission on the project; `{available, can_clean, ...}` |
| `GET /v1/app/spaces/{sid}/projects/{pid}/forks/commit?sha=` | same |

`include` keeps only known states (none = the default). PRs as in §86.2. Absolute server paths never reach a
client (a fork outside the root: its folder is `null`, its WIP row `wip:<name>`). nginx adds `forks/graph` and
`forks/commit` (both doors).

### 87.3 Web (ERI Brain Lavoro, project page, «Codice» → «Fork» → «Grafo»)

One SVG for the lanes (`js/chat/fork-graph.js`: an S curve between lanes, a node per row, the head nodes larger, a
dashed amber ring for uncommitted changes) beside a list of 30 px rows (labels for branch, PR and folder, subject,
short id, author, age). Filters «attivi / già uniti / abbandonati» (refetch), a search over message, author, commit
id, branch and folder (the other rows are dimmed, no refetch), a legend of the branches, the «X è costruito su Y»
lines. A click on a row shows the commit (message, author, date, files with +/−) and, for a fork's head, its card:
state, ↑↓, clean or not, PR, «Apri una sessione ERI Code su questo branch» (a new session on the main project with
`base` = the branch) and «Pulisci» (merged and clean, a space owner/admin, §86.3). 600 rows draw in well under 200 ms.

### 87.4 Android (ERI Brain, Lavoro project screen, «Codice»)

«Mostra il grafo» under the «Fork» card: the same rows as items of the tab's list, each lane drawn on a Canvas from
the server's segments, the labels and the subject; the filter chips refetch. Read-only: a tap on a fork's head opens
its card (state, ↑↓, clean or not, PR) with «Pulisci» when allowed.

### 87.5 Tests

- code-runner `tests/test_forkgraph.py`: the pure layout (a linear history is one lane; a branch takes lane 1 and
  converges back into lane 0; two branches on one parent; segments per row), the stacked rule (the closest unmerged
  fork, a merged one never a parent), a real repository (parents and topological order, a fork built on a fork, a
  squash-merged branch drawn off main with `merged_by: squash`, the WIP row of a dirty fork with its colour), filters
  and limit, the commit detail (files, statuses, an id that is not hex refused, an unknown one 404), the API.
- brain-assist `tests/test_code_forks.py`: filters passed through, server paths stripped, limits, the owner only in
  Personal, the commit id validated, the Lavoro routes per project permission.
- dashboard `tests/fork-graph.test.mjs` (segments, the SVG holds numbers and fixed classes only, search, legend,
  stacks, 600 rows) and the nginx allowlist; Android `core:model` `ForkGraphTest`.


