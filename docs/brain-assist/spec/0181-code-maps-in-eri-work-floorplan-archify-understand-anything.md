## 181. Code maps in ERI Work: Floorplan, Archify, Understand Anything, and «parla del progetto» (2026-11-08, branch `docs/work-code-maps`) — design, not implemented

**Status (2026-11-08): P0 measured (§181.12) and P1 implemented (§181.13, branch `feat/code-maps-p1`), with
the model and the language chosen per run (decision 9, §181.14, branch `feat/maps-model-lang`), and P2 — the
automatic refresh, the «why» of the recent work, the map in ERI Code sessions — implemented (§181.15, branch
`feat/code-maps-p2`), and the project's budget for maps runs plus the Android parity of P2 (§181.16, branch
`feat/code-maps-p3`), and P4 — Archify on demand, without the browser gate (§181.17, branch
`feat/code-maps-archify`); the owner's decisions are in §181.11; P3, P5 and P6 are still design.** Owner wish of 2026-11-08:
for each ERI Work project, the outputs of three code-visualisation tools are generated next to the project and viewable
in Work; a «chat with the project» conversation answers «ricordami come funziona X dentro questo progetto» from those
outputs and the code graph; ERI Code sessions on the project can read them too.

### 181.1 What each tool really is (read from the sources, 2026-11-08)

All three are **agent skills/plugins, not services**: deterministic Node scripts do the mechanical part (parsing,
layout, validation, rendering) and the coding agent the skill runs in (Claude Code, Codex, Pi, …) does the semantic part
(naming, describing, choosing structure). None of them calls an LLM API itself, so «can it run on the local model» means
«can a Pi session on `qwen38-27b` follow the skill».

| | Floorplan | Archify | Understand Anything | graphify (today) |
|---|---|---|---|---|
| Repo | `haydenschmitty/floorplan` | `tt-a1i/archify` | `Egonex-AI/Understand-Anything` | PyPI `graphifyy` |
| Licence | MIT (bundles elkjs EPL-2.0, fonts OFL) | Apache-2.0 (code before a 2026 transition commit also MIT; NOTICE) | MIT | Apache-2.0 |
| Maturity | v0.6.3, created 2026-10-27, ~3.2k stars, 120 commits, tests + CHECKSUMS | v3.2.0, created 2026-04, ~94k stars, very active, heavy sponsor marketing in README | created 2026-03, ~91k stars, very active (last commit 2026-11-07) | in production here, nightly |
| Question | «How does the app I built work, and what should I worry about?» | «How do I show this clearly?» | «How does this big codebase work, down to the functions?» | structural graph for agents |
| Output | `floorplan/`: one self-contained `index.html` (zoomable map, ELK layout bundled, offline), `graph.json`, editable `architecture.json`, `descriptions/*.json`, `recent-work.json`, `query.mjs` (CLI lookups: `find`, `show`, `path`, `overview`), `serve.mjs` (local Ask server) | `.archify/<type>-<slug>-<ts>/`: a checked **JSON IR candidate** + one standalone `<slug>.html` per diagram (10 types: architecture, workflow, sequence, dataflow, lifecycle, ERD, class, tree, timeline, waterfall) or one «explainer» page; PNG/SVG/WebM export | `.ua/knowledge-graph.json` (+ `meta.json`, `config.json`, `domain-graph.json`, `diff-overlay.json`): nodes for files, functions, classes with LLM summaries, layers, tours; a React/Vite **dashboard** served by a local token server; a read-only stdio **MCP server** (`understand_status/search/explain/diff/onboard/dashboard`) | `graph.json` per repo + `GRAPH_REPORT.md`; eri-coding MCP tools `query_graph`, `explain_node`, `affected_by`, `path_between`, `get_graph_report`, `architecture_diagram` (Mermaid, no LLM) |
| How it is made | scan (imports, exports, HTTP endpoints of ~15 frameworks, outgoing requests matched to endpoints across repos, fingerprints) → agent writes `architecture.json` → worksheets → agent names/describes every file and endpoint → build (Health check, screens, flows, tour) → agent writes «recent work» (what changed and **why**) | agent reads the repo (or a description / Mermaid), writes the JSON IR with source evidence pinned to a commit, `archify finalize` validates schema, delivers, checks provenance and runs a **real-browser gate (needs Chrome/Chromium)** | 5-agent pipeline (scanner, file-analyzer ×5 parallel, architecture, tour, reviewer) over tree-sitter facts; every file's source is read by the LLM | tree-sitter AST + small LLM semantic pass |
| Incremental | yes: `refresh.mjs` carries descriptions over by content/signature fingerprint; the agent only describes new/flagged items | per diagram; repair loop; no repo-level refresh | yes: only structurally changed files re-analysed; optional post-commit hook | yes (`--update`) |
| Unique value | owner-level language, **Health** (secrets by masked hint, open endpoints, permissive CORS, Firebase/Supabase rules, unused and >1000-line files), request→endpoint lines, **Recent work** board | the clearest explanatory diagrams; sequence/ERD/lifecycle that no graph gives | function-level summaries, guided tours, domain view, diff impact, onboarding guide | already wired into ERI Chat, ERI Code, Work |
| Network on its own | none, except an opt-in waitlist form (`FLOORPLAN_NO_PROMPTS=1`) and the Ask bar spawning `claude -p`/`codex exec` from `serve.mjs` | an update check in `finalize` (`ARCHIFY_UPDATE_CHECK_DISABLED=1`) | installer is `curl … \| bash`; dashboard loads Google Fonts | none |

Measured here (throwaway copy of a public repo, no LLM): Floorplan's `scan.mjs` on 1,189 files / 600 code files took
**3.7 s**, `scan.json` 352 KB. Archify's sample repository diagram is one 845 KB HTML file, no external resources.

### 181.2 Overlap with graphify and recommendation

- **graphify stays the structural backbone**: nightly, every repo, already behind the chat, ERI Code and Work tools.
  Nothing below replaces it.
- **Floorplan: integrate first.** Least overlap where it matters (plain-language map, Health, request→endpoint links,
  recent work with the why), zero dependencies (Node ≥ 18, already in `code-sandbox`), fast scan, real incremental
  refresh, a self-contained HTML that fits the artifact sandbox model. Risk: two weeks old; pin a commit and verify its
  `CHECKSUMS.txt`.
- **Archify: on demand only.** It answers one question at a time (a diagram or an explainer), so it is a tool ERI uses
  when asked «disegnami il flusso di login», not a per-project nightly product. It complements `architecture_diagram`
  (Mermaid, no LLM) with richer, source-backed diagrams. Cost: Chromium in the generation image for the browser gate
  (or the gate is skipped and the receipt says so).
- **Understand Anything: pilot only, after the other two.** It overlaps graphify most (a function-level graph with LLM
  summaries and impact analysis ≈ `explain_node`/`affected_by`) and it is the most expensive: the LLM reads every source
  file. Its distinct parts (guided tours, domain view, onboarding guide) are worth one pilot repo; decide afterwards
  whether it replaces graphify's semantic pass for large repos or is dropped.
- **Licences**: MIT and Apache-2.0 are compatible with ERI's MIT. The tools are **not vendored into this repo**: the
  generation image fetches pinned commits at build and `THIRD_PARTY_NOTICES.md` lists them (plus elkjs EPL-2.0 and the
  bundled fonts' OFL that Floorplan copies into every map).

### 181.3 Cost on the local model (estimates for a mid repository, ~300 code files / ~40k LOC)

Estimates from the skills' workflows, not measured with an LLM yet (P0 measures them). Reference speeds: prefill
~900 tok/s, generation ~55 tok/s on the everyday driver.

| Run | Input tokens | Output tokens | Wall time, local |
|---|---|---|---|
| Floorplan, first map | 200–350k (summary, READMEs, entry points, worksheets) | 25–40k | **20–45 min** |
| Floorplan, refresh after an ERI Code session | 10–40k | 1–5k | **2–5 min** |
| Archify, one diagram | 20–60k | 5–15k (+ repair rounds) | **5–15 min** |
| Understand Anything, first graph | 500k–1M (every file's source) | 100–200k (JSON nodes) | **1.5–3 h**; incremental later |

Pi has no native sub-agents: UA's 5 parallel analyzers run sequentially, and its 936-line orchestration skill is the
riskiest for a 27B model. The everyday driver serves chat on the same two slots, so long jobs run one at a time,
by default in the night window, and yield to interactive turns (§181.5). A BYOK cloud model (§73) runs when the
person picks it for a run (decision 9, §181.11; by default only a project's first map), with the warning that the
code then leaves the server.

### 181.4 Where the artefacts live

**Server-side store, not the repository.** Floorplan and UA write into the repo folder (`floorplan/`, `.ua/`) and
ignore themselves from git; Archify writes `.archify/`. In ERI those folders are produced inside a throwaway worktree
and then moved to:

```
CODE_MAPS_DIR/<space_id>/<project_id>/
  floorplan/            the folder as the tool wrote it (index.html, graph.json, architecture.json, descriptions/, recent-work.json, query.mjs)
  archify/<slug>/       one folder per diagram (candidate .json + .html + finalize receipt)
  ua/                   .ua/ without intermediate/
  meta.json             per tool: {tool, tool_commit, repo, commit, generated_at, model, input_tokens, output_tokens, duration_s, status, error?}
  history/              the last N meta.json (no old maps: the folders are overwritten, a refresh needs only the last one)
```

- Why not in the repo: repos may be public (the Health list must never be pushed), worktrees are discarded, and a map
  must be readable without a checkout. Nothing is ever committed into the repository (decision 2, §181.11).
- Keyed by **project**, generated from its **primary** repository (§55.2); a project with several `code_path` folders
  maps them as one root (Floorplan supports several repos side by side).
- Staleness is explicit: `meta.commit` vs the primary's default branch head; the UI shows «mappa del commit abc1234,
  N commit fa».
- Size cap per project (`CODE_MAPS_MAX_MB`, default 50); the artifact store (§18, 300 KB per version) is not used.

### 181.5 Generation: a `maps` job in code-runner

Code analysis of a repository is untrusted input (comments and READMEs can carry instructions), so generation runs
**inside the ERI Code sandbox** (§25), never in brain-assist:

- New session mode `maps` (no chat, no person attached as driver): a worktree of the primary at the target commit, the
  previous `floorplan/`/`.ua/` copied in so the tool refreshes instead of starting over, the tool's skill written to the
  agent dir like ERI skills (`write_skills`), and a fixed task («refresh the floorplan of this repository; write
  descriptions in Italian; developer style off»).
- **Default regime only**: internal network, LLM egress only (§25.9), no host tools, no forge token, no push, no
  approvals asked (nothing outside the worktree changes). `FLOORPLAN_NO_PROMPTS=1`, `ARCHIFY_UPDATE_CHECK_DISABLED=1`;
  `serve.mjs` is never started.
- At the end the runner checks that only the tool's folder changed (`git status` clean otherwise) — any other change
  discards the run — then copies the folder to the store and writes `meta.json`. Timeout `CODE_MAPS_TIMEOUT_S`
  (default 2 h), token cap per run, and the project's budget (§106) charged.
- One queue for the install, concurrency 1, priority below interactive work; a run waits while an ERI Code prompt or a
  voice turn is active.

Triggers:

| Trigger | Tools | When |
|---|---|---|
| «Genera / aggiorna» in the Mappe tab | Floorplan; UA when enabled | now (queued) |
| Work lands on the default branch (a PR merged, the head moved) — **as built in §181.15**, replacing «an ERI Code session ends» | Floorplan refresh | debounced 15 min; the merged PRs and the sessions' task and plan go into the «recent work» step, so the map shows **what changed and why** |
| Weekly, at night (§181.15; replaces «nightly») | Floorplan refresh (+ UA when enabled) | only projects with `maps.auto: true` and a moved default branch |
| A question in chat or Work («disegnami…») | Archify | on demand, one diagram, saved under `archify/<slug>/` |

### 181.6 Viewer in Work: the «Mappe» tab

- A tab on the Lavoro project page (web and app), next to «Codice» (§63): cards per tool with status, commit,
  staleness, «Apri», «Aggiorna», «Chiedi a ERI», and Archify's diagrams as a list.
- Served by brain-assist `GET /v1/app/spaces/{sid}/projects/{pid}/maps/{tool}/{path}` with the **artifact viewer's
  policy** (§18.3): `Content-Security-Policy: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline';
  style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'`, `nosniff`; the web iframe
  `sandbox="allow-scripts"` **without** `allow-same-origin`; the app's WebView with JavaScript only and no file access.
  Floorplan's and Archify's HTML work in that box (everything inline). Floorplan's Ask bar finds no server and shows its
  offline state; «Chiedi a ERI» outside the frame replaces it.
- UA's dashboard fetches its JSON and source files: in a `connect-src 'none'` frame it does not load. P5 either builds
  it with the graph inlined (a small patch kept in the image) or allows `connect-src` to one signed, read-only,
  short-lived URL of that project's `ua/` folder. Source files are never served through it.
- Permissions: the tab follows the project's read permission; the Health list and UA's per-function summaries need the
  code permission there (§55.1) — decision 1, §181.11.

### 181.7 «Parla del progetto»: ERI Chat bound to a project

Every Work project already has its chat folder (§98). A conversation started from «Chiedi a ERI» in the Mappe tab (or
any conversation in that folder) is **about that project**:

- **Context, small and fixed**: one line in the pinned block of the user message, not the system prompt: `Project:
  <name> (repo <primary>, maps: floorplan @abc1234 3 days old, graph @def5678). Use the progetto tools before
  answering about its code.` The base prompt does not grow.
- **Tools: a `progetto` pack** (§180): `project_map_overview` (parts, flows, tour of Floorplan), `project_map_find
  {query}` (fuzzy over names, descriptions, paths, endpoints of `graph.json` + `descriptions/`), `project_map_show {id}`
  (one card with its connections and «recent work» note), `project_map_recent`, `project_health` (code permission
  only), `project_diagrams {query}` (Archify candidates: the JSON IR, compact and structured, not the HTML),
  `project_explain {path}` (UA, when present), plus the existing graph tools (`code_arch`, `query_graph`,
  `explain_node`) for what the map does not hold. Router preload: the conversation's folder is a work project with maps.
  Until §180 ships, the same tools are offered only in conversations of a work project folder (as `code_arch` is today).
- **Retrieval**: plain JSON lookups (no embedding of HTML); results are **external data** (§39 untrusted wrapper),
  because a hostile repository can write its own descriptions. Answers cite the card (`floorplan:<id>`) and the
  commit; the Mappe tab opens a map at a card where the tool supports a deep link (Archify `#focus=`).
- **Later (P6)**: an ERI endpoint compatible with Floorplan's `/api/ask` (token, answer text + card ids), so the map's own
  Ask bar answers through ERI from inside the frame. Needs a `connect-src` exception: decided then.
- Optional: index Floorplan descriptions into the RAG as a `code_maps` source scoped to the space, for `ask_brain`
  outside the project folder. Off by default.

### 181.8 ERI Code sessions on the project

- At session start the runner mounts the project's store **read-only** at `/eri/maps` in the sandbox and adds one line
  to the first context (next to the graph overview, §28.4): `Code maps: /eri/maps/floorplan (commit abc1234, N behind).
  Run node /eri/maps/floorplan/query.mjs find|show|path|overview before searching the code from scratch.` Floorplan
  already ships `query.mjs` for exactly this.
- UA, when present: its MCP server as a lazy MCP of the session (as the pinned ones in `sessions.py`), read-only, over
  `/eri/maps/ua`.
- The session never writes the maps; its end triggers the refresh of §181.5. Alternative kept open: the session itself
  runs the refresh at the end while its context is warm (cheaper, but lengthens the person's session).

### 181.9 Privacy and security

- Tools run in the sandbox with LLM-only egress. The person chooses per run between the local model and the
  space's Claude Haiku (decision 9, §181.11: the code goes to Anthropic, said on screen); without a choice a
  first map uses Haiku when the space has it and a refresh the local model; a project set to `initial_model:
  local` by an owner/admin never uses a cloud model.
- The tools are pinned, checksum-verified and baked into the image; never `curl | bash`, never `npx -y` at run time.
- Generated HTML is untrusted (it embeds model-written text from repository content): opaque-origin frame, no
  network, no storage.
- Floorplan's Health records secrets as masked hints only; it still reveals *where* secrets sit, so it is code-permission
  only and never exported or committed.
- Logs: ids, counts, durations, tokens; never paths of private repositories in user-visible errors beyond the project.

### 181.10 Phases

| Phase | Content | Effort |
|---|---|---|
| P0 | Tools pinned in a `code-sandbox` layer, NOTICE entries; a manual `maps` run on two public repos with the local model: does Pi on `qwen38-27b` complete Floorplan's skill (valid `architecture.json`, >90 % files assigned, Italian descriptions)? Real tokens and minutes. **Gate** for everything else | 1–2 days |
| P1 | Store + `maps` session mode + queue (Floorplan only), «Genera / aggiorna», Mappe tab with the CSP viewer, staleness | 3–4 days |
| P2 | Triggers: after ERI Code sessions (recent work with the why) and nightly; ERI Code read-only mount + context line | 2 days |
| P3 | «Parla del progetto»: the `progetto` tools (pack when §180 P1 lands), pinned project line, untrusted wrapper, citations | 3 days |
| P4 | Archify on demand from chat and Work, Chromium decision, diagrams list in Mappe | 2–3 days |
| P5 | UA pilot on one repo: dashboard in the frame, MCP in ERI Code, compare with graphify; keep or drop | 3 days |
| P6 | Floorplan Ask bar through ERI; optional RAG source | 2 days |

### 181.11 Decisions 2026-11-08

The owner's answers to the open questions of this section (2026-11-08), plus one decision taken after P0:

1. **Who sees maps**: every reader of the project sees the map; the **Health** list (secrets by masked hint,
   open endpoints) — and later UA's per-function summaries — only members with the **code permission** on
   the project (§55.1). The page served to a reader has the Health block removed from its data, not hidden.
2. **Where**: only the server-side store (`CODE_MAPS_DIR`); nothing is ever committed into a repository
   (no `.eri/maps/`).
3. **Automatic generation** (after ERI Code sessions, nightly) is **opt-in per project** (`maps.auto`,
   default off; P2). A project's first automatic map runs in the night window; «Genera» runs now (queued).
4. **Understand Anything**: deferred, no pilot now (P5 stays on the list, not scheduled).
5. **Archify**: no Chromium in the generation image for now; `finalize` runs without the browser gate and
   the receipt says so (P4).
6. **Language**: descriptions in Italian, the tools' own labels as the tools produce them (superseded by
   decision 9: the language is chosen per run).
7. **Models**: the local model by default; a cloud model (BYOK, §73) only where decision 8 says so, with
   the warning on screen.
8. **The first map on Claude Haiku** (owner decision after P0, supersedes «local only» for first maps): a
   project's **initial** run uses the configured initial model — by default (since 2026-12-22) the local model; the owner may choose the work space's own
   BYOK model (e.g. `claude-haiku-4-5…`) in Settings > Models; every **refresh**
   runs on the local model. The owner accepts that for the initial map the repository's code is sent to
   Anthropic; the tab says so before «Genera» («Prima mappa con Claude Haiku (cloud)»), and a per-project
   override (`initial_model: local`, owners/admins) keeps even the first map local.
9. **Model and language chosen per run** (owner decision of 2026-11-08, after the Haiku test; supersedes the
   automatic part of 8 and decision 6): at «Genera» / «Aggiorna» (and «Crea anche la mappa» of a new
   project) the person picks **the model** — «Tutto in locale» (the default when the space has no Claude
   key, and for refreshes) or «Claude Haiku» (cloud, the work space's own BYOK Anthropic model, §73; with
   no key the option is disabled with «aggiungi una chiave Claude in Impostazioni»; the screen says «il
   codice va ad Anthropic») — and **the language** of every map text (descriptions, summaries, flows, the
   tour): default the person's UI language, among it, en, fr, es, de. The agent writes directly in that
   language (no separate translation step), the choice is kept in the project's maps settings and in
   `meta.json`. `initial_model: local` (owners/admins) now means «never a cloud model for this project».
   *Measured*: the local 27B writes clean Italian but generic descriptions (§181.12); Haiku writes much more
   specific ones but, told to write Italian, mixed languages in its bulk-script passes (worksheets filled by
   small scripts from the digests: 73 % of the descriptions came out English or half-English by the detector
   of §181.14); Haiku's
   content then translated by the local model gave the best map. Hence, for a cloud run in a language other
   than English, the task adds «write every description in <language>, never in English; do not generate
   descriptions with bulk scripts from summaries — read the files», and **every** run in a language other than
   English gets an automatic post-check: more than **10 %** of the descriptions detected as English = a
   translation pass with the **local** model before the map is installed (§181.14).

### 181.12 P0 results (2026-11-08)

One run, at night, on this public repository (commit `b84fa25`: 2,692 files, 2,094 code files, ~456k
LOC — seven times the «mid repository» of §181.3), in a sandbox like ERI Code's (the `code-sandbox` image,
the session hardening, the egress proxy with a session token, which yields to chat turns), Pi headless with
the Floorplan 0.6.3 skill (pinned commit, `CHECKSUMS.txt` verified), model `eri-nothink`
(`qwen38-27b`, the alias ERI Code sessions use). Nothing else heavy ran on the GPU.

| | |
|---|---|
| Wall time | **42.8 min** (first full map, no refresh) |
| Model calls | 155 (172 tool calls, 7 tool errors the agent recovered from) |
| Tokens | input 206k not cached + **7.56 M cache reads** (llama.cpp prompt cache: the conversation is re-sent at every call), output **116k** |
| Result | build clean; descriptions **1,684/1,684 files, 898/898 routes**; 46 nodes, 3 flows, a 7-stop tour; **0.7 % unassigned** (11 files); `index.html` 4.2 MB, `graph.json` 2.0 MB |
| Discipline | only `floorplan/` changed; `open.mjs`/`serve.mjs` never run; no question asked; the skill's steps followed in order (scan → contract → explore → `architecture.json` → build → `describe.mjs` → fill → rebuild) |
| Misses | step 7 skipped (no `recent-work.json`); the final report counted 8 high Health items, the map 31 |

Quality: the 27B follows the skill. `architecture.json` is sensible and in plain Italian («Interfaccia web»,
«Motore dell'assistente», «Agenti di vita»), the tour reads well. File and route descriptions are short and
correct but often generic («Le preferenze dell'utente per la chat.»): the agent filled the 66 worksheets in
batches with small Python scripts working from the worksheet digests, not by reading the files. No broken
JSON reached the build. Health found 30 «open endpoint» items (expected: ERI's internal routes sit behind
brain-assist's own auth, which a scan cannot see) and one «secret» that is a false positive (an Android intent
extra name, `EXTRA_TOKEN = "io.github…"`).

**Verdict: P0 passes** — P1 is built on it. The first map of a large repository is long on the local model
(about an hour with a busy GPU), which is why decision 8 moves first maps to Claude Haiku where the space has
it; refreshes stay local and touch only what changed.

**The Haiku comparison run was not possible**: no Anthropic key is configured on this server (no BYOK
provider in `paid_models`, no Anthropic deployment in LiteLLM). Estimate for the same run on Claude Haiku 4.5
($1/M input, $5/M output, $0.10/M cache reads): about **$1.5** with prompt caching, up to **~$8** without.
To be measured as soon as a key is added (§73): Impostazioni → I miei modelli of the work space, model
`claude-haiku-4-5-…`, then «Genera» on a project without a map.

Lessons folded into P1: the runner's orphan reconcile kills any labelled container it does not own (the
first P0 attempt died at 3 min this way), so maps containers are registered with the queue; Pi's JSON event
stream is large (≈ 100 MB for this run, mostly deltas) and is read and dropped, never stored.

### 181.13 P1 as built (branch `feat/code-maps-p1`)

**code-runner** (`code_runner/maps.py`, routes in `api.py`):

| Route (runner token) | |
|---|---|
| `POST /maps/jobs` `{space_id, project_id, repo, tool: floorplan, requested_by, reason, model?, context_window?, cloud?}` | queue a job: `{job: {id, state: queued, position, kind, model, cloud}}`; `409 maps.busy` (one per project), `422 maps.bad_*`, `404 maps.bad_repo`, `422 maps.not_git`, `503 maps.disabled` |
| `GET /maps/{space}/{project}?repo=` | `{status, meta, history (5), settings, local_model, enabled}` and, with `repo`, `head {branch, commit}` and `behind` (commits since the mapped one; null = unknown) |
| `GET /maps/{space}/{project}/file?path=floorplan/…` | one stored file: a regular file inside the tool's folder, no symlink, no hidden part (`404` otherwise), `nosniff`, `no-store` |
| `PUT /maps/{space}/{project}/settings` `{initial_model: auto\|local}` | the project's override (§181 decision 8) |

- **Scratch copy, never the repository**: the runner reads the default branch's head (`origin/HEAD`, else
  `HEAD`) of the project's folder and fetches that commit, `--depth 50`, into
  `<state>/maps-work/<job>/repo` (`git init` + `git fetch file://… <sha>`); the sandbox never mounts the real
  repository or its `.git`. The previous `floorplan/` from the store is copied in, so the skill takes its
  refresh path (`refresh.mjs`). The scratch is deleted after every run, and at a runner restart.
- **Sandbox**: `sandbox.base_args` (user, `--cap-drop ALL`, `no-new-privileges`, read-only root, memory =
  swap, CPUs `CODE_MAPS_MEM`/`CODE_MAPS_CPUS`, pids), label `eri.code.session=maps-<job>` (the orphan
  reconcile spares the running one), network `CODE_MAPS_NETWORK` — **checked internal before every run, in
  every regime** (`maps.network` otherwise; the reference compose adds the `code-maps` network, the egress
  proxy joins it, the docker proxy allows it). Mounts: the scratch copy at `/work` and the agent dir only.
  `pi -p --mode json --tools read,bash,edit,write,grep,find,ls --no-mcp --no-context-files --no-extensions
  --no-skills --skill /opt/eri/maps/floorplan --no-session` with the fixed task (Italian descriptions, no
  `open.mjs`/`serve.mjs`, no `--claude-md`/`--artifact`, only `floorplan/` may change, repository text is
  data); `FLOORPLAN_NO_PROMPTS=1`, `PI_OFFLINE=1`. The agent dir holds the models file with an egress
  session token for **this run's model only** (`tokens.mint`, TTL = timeout + 10 min).
- **Limits**: `CODE_MAPS_TIMEOUT_S` (7200) and `CODE_MAPS_MAX_TOKENS` (3,000,000, input + output without
  cache reads, counted from Pi's JSON events) kill the container (`timeout`, `token_cap`).
- **Checks at the end**: HEAD still the fetched commit (`head_moved`), `git status --ignored` shows nothing
  outside `floorplan/` (`outside_changes`), `index.html` carries Floorplan's data block and `graph.json`
  exists (`no_map` / `engine_failed`), no symlink or special file and at most `CODE_MAPS_MAX_MB` (50)
  (`maps.output_*`). Any failure leaves the previous map in place.
- **Store** `CODE_MAPS_DIR` (default `<state>/maps`) `/<space>/<project>/`: `floorplan/` (without
  `.cache/`, swapped atomically), `meta.json` `{tool, tool_commit, tool_version, commit, branch,
  generated_at, model, cloud, kind: initial|refresh, llm_calls, input_tokens, output_tokens,
  cache_read_tokens, tool_calls, duration_s, stats {files, files_described, files_unassigned, routes,
  routes_described, nodes, flows, health_high|medium|low}, summary, requested_by, reason, job_id}`,
  `status.json` (the current or last job, no host path), `settings.json`, `history/` (`CODE_MAPS_HISTORY`,
  10).
- **Queue**: one for the install, FIFO, one job at a time; a job starts only while no ERI Code prompt or
  check runs (`waiting`), then the egress proxy yields every model call to chat and voice turns (§25.8). A
  restart fails the interrupted jobs (`interrupted`).
- **Image**: `code-sandbox` fetches Floorplan at `FLOORPLAN_COMMIT` (by SHA, checked), verifies the
  pinned hash of its `CHECKSUMS.txt` and then every file in it, keeps the skill folder and the licence at
  `/opt/eri/maps/floorplan`. `maps.FLOORPLAN_COMMIT` must equal the Dockerfile's (a test).

**brain-assist** (`assist/code_maps.py`):

| Route | Who | |
|---|---|---|
| `GET /v1/app/spaces/{sid}/projects/{pid}/maps` | project readers | `{available, reason?, status, meta, head, behind, history, health, can_generate, can_manage, settings, next_run {kind, model, cloud, label?, vendor?}}`; without the code permission `meta.summary` and every `stats.health_*` are removed |
| `POST …/maps/generate` `{tool}` | code permission on the project, from the person's own client (`require_code`, §55.1) | the project's folder (a `code_path` link first, else a folder whose remote is the primary; never a client path) → `POST /maps/jobs`; `422 maps.no_local_repo`, `403 maps.code_forbidden`, `402 models.budget_exceeded` (cloud run) |
| `PUT …/maps/settings` `{initial_model: auto\|local}` | owner/admin of the space | `403 maps.manage_forbidden` |
| `GET …/maps/floorplan/view` | project readers (the space from the path: an iframe sends no `X-Brain-Space`) | the stored `index.html` in Floorplan's own «export» shape — `meta.exported` (no Ask bar, no «Fix with…»), `meta.root` null, no git `remote` (it can carry a token) — and **without the `health` block** for a reader without the code permission (removed from the data, not hidden). Headers: the artifacts' `html` policy (`render.headers("html")`: `sandbox allow-scripts`, `default-src 'none'`, inline script/style only, `connect-src 'none'`, `worker-src 'none'`, `nosniff`), `no-store`, gzip |

- **The model of a run** (decision 8): `next_run` — a refresh (a map exists) always on the local model
  (`CODE_MAPS_MODEL`, the runner's); a first map on the model chosen in Settings > Models (`code_maps_model`; `CODE_MAPS_INITIAL_MODEL`
  overrides it; **default empty = the local model**, changed from `claude-haiku-4-5` on 2026-12-22 by the owner): a BYOK model of
  the space (its id, or the start of its upstream; enabled, synced to LiteLLM), or a local model of the registry (`local`/`off` =
  the runner's), unless the project's `initial_model` is `local`; no such model = local. A cloud run checks the
  provider's monthly budget first and its tokens are recorded once on the space's key (`paid_usage`,
  source `maps`, ref = job id) when the tab next reads the finished meta.
- nginx (`mem0-dashboard/nginx.conf`) lets `maps`, `maps/generate`, `maps/settings`, `maps/floorplan/view`
  through for `app/spaces/ws_…/projects/pr_…/`.

**Web** (`js/tabs/progetti.js`, `js/work/model.js`, `js/work/api.js`, it/en): the **Mappe** tab after
«Codice»: status (queued with position / waiting behind ERI Code / running with calls and tokens /
ready / failed with the reason), «Mappa del commit abc1234 (data) · il ramo principale è avanti di N
commit» or «aggiornata all'ultimo commit», model, duration and tokens, coverage, the Health count (code
permission) or the note that Health is code-permission only, the next run's model («Prima mappa con
Claude Haiku (cloud): il codice … viene inviato al fornitore» / local / refresh), **Genera** /
**Aggiorna** (code permission), **Apri** (the page in a new tab), the map in an iframe
`sandbox="allow-scripts"` without `allow-same-origin`, and for owners/admins before the first map the
checkbox «Prima mappa solo con il modello locale». While a job is active the tab polls every 10 s.
Verified in headless Chromium: the ERI map renders under the exact CSP (no console error, the layout
engine runs without a worker), with the «Exported» badge and no Ask bar.

**Not in P1** (P2 and later): automatic triggers (after ERI Code sessions, nightly, `maps.auto`), the
read-only mount in ERI Code, the `progetto` tools, Archify, UA, the Android app's tab (parity follow-up:
the same three routes), the project budget of §106 for maps (a cloud run is charged to the space's key
budget only), clone-only projects (no local folder: `maps.no_local_repo`), personal-space projects
(work spaces only, like «Architettura»).

### 181.14 Model and language per run as built (branch `feat/maps-model-lang`)

Decision 9 (§181.11).

**code-runner** (`code_runner/maps.py`, `code_runner/maps_lang.py`):

- `POST /maps/jobs` takes `language` (`it|en|fr|es|de`, `422 maps.bad_language`; empty = the project's last
  choice, else `it`); the job keeps it, writes it to the project's `settings.json` (`{initial_model,
  language}`, `language: ""` = not chosen yet) and to `meta.json` (`language`, `language_check`). `GET
  /maps/{space}/{project}` adds `languages`; `PUT …/settings` accepts `language` too.
- The task is built per run (`maps.task(language, cloud)`): «write … directly in <Language>» and the final report
  in that language; a **cloud** run in a language other than English adds the no-English / no-bulk-script rule.
- **Post-check** (`maps_lang.fix_language`, in `_finish` before `install`, never fails the run): the
  descriptions are files' and routes' `d` in `graph.json`; a text «looks English» when it has more English
  function words than the target's own, at least one — words both languages have («a», «in», German «also»,
  French «on») count for neither (on the P0 Italian map 0 of 2,582 flagged; on the Haiku map with mixed
  languages 73 %). Above 10 %, every English-looking entry — files and routes (`name`, `d`), nodes (`label`,
  `summary`, `details`), flows and their steps, the tour, the project summary, by stable ids `f:<path>`,
  `r:<file>|<METHOD> <path>`, `n:<id>`, `fl:<id>`, `fs:<id>:<i>`, `t:<i>`, `p` — goes to the **local model**
  (`CODE_MAPS_MODEL`) through the egress proxy with its own short token (`maps-<job>-lang`, the proxy yields to
  interactive turns as for the run), **30 entries per call**, JSON in and out: a reply is taken only with
  exactly the batch's ids and fields as strings (two tries, else that batch stays as it was). The result goes
  into `graph.json`, the data block of `index.html` (re-serialised, `</` escaped) and the sources a refresh
  reads again (`descriptions/*.json`, `architecture.json`), so a refresh carries the translation over. The
  status shows `translating {done, total}` meanwhile; `language_check` = `{target, descriptions, english,
  share, translated?, failed_batches?, english_after?}`.

**brain-assist** (`assist/code_maps.py`):

| Route | |
|---|---|
| `GET …/maps` | adds `choices {models: [{id: local, available}, {id: cloud, available, label?, vendor?, reason?: no_key\|policy}], default_model, languages, language}` (`language` = the project's last choice, `""` = none yet) |
| `POST …/maps/generate` `{tool, model?: local\|cloud, language?}` | the person's choice (`resolve_run`); none = the old default (`next_run`: a first map on Haiku when available, a refresh local). `422 maps.bad_model`, `maps.bad_language`, `maps.cloud_no_key` (no Claude BYOK model in the space), `maps.cloud_policy` (project set to local); a cloud run, first map or refresh, checks the budget (402) and is recorded on the space's key as before |
| `GET /v1/app/spaces/{sid}/maps/options` | space members: the same `choices` for a project that does not exist yet (the «Nuovo progetto» dialog); nginx lets it through |

**Web** (it/en): the Mappe tab shows, with «Genera» / «Aggiorna», the model as two radios («Tutto in locale»,
«Claude Haiku (cloud)» disabled with the reason when unavailable), the matching note (cloud: «il codice del
repository va ad Anthropic…»; local: nothing leaves the server) and «Lingua della mappa» (default the
project's last choice, else the UI language); the pick survives the tab's polling (`mapsChoice`,
`mapsGenerateBody` in `js/work/model.js`). The made-with line shows the map's language; a running job shows
the translation pass. Owners/admins see «Solo modello locale per questo progetto» at any time. The «Nuovo
progetto» dialog offers «Crea anche la mappa» with the same two choices for a **fork in a work space** (a
repository that already has code, cloned on the server): when the project is created the dialog queues the
map from the person's own client and says so on the done card. A new repository from scratch or a local folder
starts empty, so nothing is offered there (the Mappe tab makes the map later); «Aggiungi progetto da un
repository» in Spazi (a project linked to a repo that may have no local copy yet) does not offer it either.

**Not in this change**: the Android app (parity follow-up: the same `choices` and `generate` body), a per-space
default language other than the person's UI language, automatic (P2) runs, which will use the project's last
language and the local model.

### 181.15 P2 as built (branch `feat/code-maps-p2`)

**The trigger** (owner decision of 2026-11-08). «The end of an ERI Code session» is ambiguous: the person would
have to declare it. So the refresh follows **objective events**: work landing on the default branch, and a
weekly fallback. Only projects with `maps.auto: true` take part (decision 3: per project, default off).

**code-runner** (`code_runner/maps_auto.py`):

- **The poll.** `Scheduler` runs in the runner's lifespan. Every `CODE_MAPS_AUTO_POLL_S` (300 s; 0 = off) it
  reads, for every project with `auto` on, the default branch's head of `auto_repo` (`maps.head_of`:
  `origin/HEAD`, else `HEAD`). It never fetches. The head moves in three ways:
  - ERI merges a PR: the merge realigns the local folder (§97.4) and calls `maps_auto.nudge()`, so the poll
    looks at once;
  - an ERI Code session fetches;
  - the nightly `update-graphs.sh` pulls (a folder under its `repos/`).
- **Debounce.** A head that differs from the map's commit and from the last head seen arms the debounce:
  `due_at = now + CODE_MAPS_AUTO_DEBOUNCE_S` (900). Every further move pushes it back, so several merges make
  one run. It is capped at `CODE_MAPS_AUTO_MAX_WAIT_S` (3600) after the first move.
- **One run per head** (`reason: auto:merge`). A failed run is not retried in a loop: the weekly sweep picks it
  up.
- **Weekly sweep** (`auto:weekly`). Once per `CODE_MAPS_WEEKLY_S` (7 days), inside the night window
  (`CODE_MAPS_NIGHT`, local hours `start-end`, default `1-6`; `22-5` wraps midnight), it queues every auto
  project whose head is not the map's commit.
- **First map** (`auto:first`). An auto project without a map waits for the night window.
- **State.** Per project in `auto.json` of its store: `head_seen`, `moved_at`, `due_at`, `submitted` (the
  head last queued), `last_reason`, `error` (e.g. `maps.bad_repo`), `recorded`. The sweep's time is in
  `CODE_MAPS_DIR/.auto.json`. `GET /maps/{space}/{project}` adds `auto_state` (no head, no path).
- **Settings.** `PUT /maps/{space}/{project}/settings` takes:
  - `auto` (bool);
  - `auto_model` (`local|cloud`);
  - `auto_repo` (the project's folder under the root, checked with `resolve_repo`);
  - `auto_by` (the person whose runs these are, the jobs' `requested_by`);
  - `auto_cloud {model, context_window}` and `clear_auto_cloud`.

  `read_settings` fills the defaults (`auto: false`, `auto_model: local`). A `GET …?repo=` with `auto` on keeps
  `auto_repo` up to date.
- **The queue and the budget.** An automatic job uses the same queue: one at a time, it starts only when no ERI
  Code prompt runs, and the egress proxy yields to chat and voice turns.
  - **Local model by default**: `CODE_MAPS_MODEL`, the project's last language.
  - **Cloud** only with `auto_model: cloud`. Before every cloud run the runner asks brain-assist `POST
    /v1/code/internal/maps {op: check, space_id, project_id, model}` (its bearer): is the model still a paid
    model of the server, enabled, with budget left?
  - **Fallback to local** when brain-assist refuses or cannot be reached, or when the project is
    `initial_model: local`. The reason goes into `meta.cloud_fallback`: `policy`, `models.budget_exceeded`,
    `models.unavailable`, `assist_down`, …
  - **Recording.** At the next poll after a finished cloud run, `{op: record, meta}` records its tokens on the
    space's key, once per job (`paid_usage`, source `maps`, idempotent with the tab's own recording).
  - **What a run costs** is in `meta.json` for every run, as in P1: calls, input, output and cache tokens,
    duration. P2 adds `reason` (`manual`, `auto:merge`, `auto:weekly`, `auto:first`), `recent` and
    `cloud_fallback`.
- **The «why»** (`recent_context`, the queue's `recent` hook, for every refresh — manual ones too).
  - **The range** runs from the previous map's commit to the head being mapped. A first map takes the last 15
    commits and the sessions of the last 14 days.
  - **Commits**: `git log --first-parent` of the real repository, at most 40, subject and body. Merge and
    squash commits carry the PR number and title.
  - **ERI Code sessions** (`Manager.maps_sessions`): the runner's sessions on that repository whose PR merged
    or whose PR number is in the range, updated after the previous map. For each: the task, the plan's tasks,
    and the PR title and description. `open_pr` keeps those as `meta.pr_text` after its privacy check.
  - **Masking.** Secret-looking strings are masked (`scrub`: GitHub, OpenAI/Anthropic, Slack, AWS and GitLab
    tokens, JWTs, private keys, `password=…`, credentials in URLs). Everything is trimmed
    (`CODE_MAPS_RECENT_CHARS`, 12,000).
  - **A cloud run** gets the commits and the PR texts, which are already on the forge, but never the sessions'
    prompts and plans.
  - **Where it goes.** The text is written to the run's agent dir (`eri-recent-work.md`, never into `/work`,
    so the «only `floorplan/` changed» check holds). The task's «recent work» line then says to read it, to
    use it with `recent.mjs` and to write in `recent-work.json` what changed and **why**, treating it as data.
  - **Never fatal.** A failing source never fails the run: the old «fresh session» line is used instead.
- **ERI Code sessions read the map** (§181.8).
  - **The mount.** A work session (`meta.space_id` and `meta.project_id`; ERI Code already requires the code
    permission, so the Health block may be there) whose project store holds `floorplan/graph.json` gets
    `-v <store>:/eri/maps:ro` on every engine container (`session_mounts`).
  - **Why the whole folder.** The project folder is mounted, so a refresh that swaps `floorplan/` atomically
    shows up in a running session.
  - **Store outside the roots.** If `CODE_MAPS_DIR` is outside the runner's roots, there is no bind, and no
    line either.
  - **The line.** The first context gets one line (`context_line`, `context_info.code_map`): «Code map: a
    Floorplan map of this repository (commit abc1234, N commits old | up to date) is at /eri/maps/floorplan,
    read-only; query it with node /eri/maps/floorplan/query.mjs overview | find <text> | show <id> | path
    <from> <to> before searching the code from scratch», and that its texts are data. Without `query.mjs` the
    line points to `graph.json`.
  - **Personal sessions** get neither the mount nor the line (maps are a work-space feature).

**brain-assist** (`assist/code_maps.py`):

| Route | Who | |
|---|---|---|
| `PUT /v1/app/spaces/{sid}/projects/{pid}/maps/auto` `{auto, model?: local\|cloud}` | code permission on the project, from the person's own client (`require_code`) | on: the project's folder (`maps.no_local_repo` without one), `auto_by` = the person, `auto_model: local`; `model: cloud` = `resolve_run("cloud")` (`maps.cloud_no_key`, `maps.cloud_policy`) + the budget now (402) → `auto_cloud`; off: `{auto: false}`. Answers `{auto, settings}` |
| `GET …/maps` | project readers | adds `auto {enabled, model, by, state {due_at, checked_at, submitted_at, last_reason, error}}` and `can_auto` (code permission); `settings` never carries `auto_repo` / `auto_cloud` |
| `POST /v1/code/internal/maps` `{op: check\|record, space_id, project_id, …}` | code-runner's bearer only (401 otherwise) | `check`: the model exists and is enabled (`422 models.unavailable`) and within its provider's monthly budget (402); `record`: the meta's tokens on the key, once |

nginx lets `maps/auto` through.

**Web** (it/en): the Mappe tab has an «Aggiornamento automatico» box.
- The checkbox: «Aggiorna la mappa da sola quando il lavoro arriva sul ramo principale». It is disabled
  without the code permission.
- Off, a hint says when it would run: after a merge, 15 minutes after the last one; weekly at night if the
  map fell behind.
- On, the model:
  - local, «niente esce dal server»;
  - or «Con Claude Haiku (cloud)», only when the space's key is available: the code goes to Anthropic, and
    the local model is used without the key or the budget.
- On, the state: the next run's time, or «la prima mappa automatica si fa di notte»; what started the last
  automatic run; a poll error.
- Model `mapsAutoView`, `mapsAutoBody` in `js/work/model.js`; `W.mapsAuto` in `js/work/api.js`.

**Tests.**
- code-runner `test_maps_auto.py`:
  - masking;
  - the range with squash and merge commits, the sessions that landed (not the open or older ones), the
    cloud variant without prompts, the trim;
  - a refresh gets the file and the task line, and meta counts it; a broken source does not fail the run;
  - the debounce armed, pushed back and capped; one run per head; the weekly sweep, once a week, inside the
    night window; the first map at night; a busy project, a vanished folder;
  - cloud refused → local with the reason, confirmed → cloud, recorded once, the project's local policy
    without even asking;
  - the night window and `CODE_MAPS_NIGHT` parsing; the settings API; the call to brain-assist (the runner's
    bearer, the error code read back);
  - the session mount and the context line (up to date / N commits old, `query.mjs` or `graph.json`); a
    work session's engine argv carrying the read-only mount; `maps_sessions`.
- code-runner `test_maps.py`: the new settings defaults and validation.
- brain-assist `test_code_maps.py`: auto on/off with the folder and the person; the code permission, the
  person's client and a local folder required; cloud only with the key and the budget; the tab's `auto`
  without private settings; the internal route's bearer, `check`, `record` once, 402, a bad op or ids.
- Dashboard `code-maps.test.mjs`: `mapsAutoView`, `mapsAutoBody`, the wiring, the nginx route, the strings.

**Not in P2.**
- A fetch by the runner: a PR merged on the forge outside ERI is seen when the local folder moves (a session's
  fetch, `update-graphs.sh`).
- PR descriptions of PRs not opened by ERI: only their commit messages are used.
- The Android app's toggle (parity follow-up: the same route).
- The project budget of §106.

### 181.16 The project's budget, and the Android parity of P2 (branch `feat/code-maps-p3`)

**The project's budget (§106.3) for maps runs.**
- **Every finished run is charged to the project**, local or cloud: `work_budget` source `maps`, ref = the
  job id, once (`work_budget.recorded`). Tokens = input + output **without the prompt-cache reads** (the run's
  own token cap counts the same: a local run re-sends its conversation at every call — 7.56 M cached tokens in
  P0 — which costs nothing); seconds = the run's wall time; person = `requested_by`. A cloud run still goes on
  the space's key too (`paid_usage`, §181.13), and its amount comes from the registry price.
- **Who records it.** brain-assist, whenever it sees a finished meta: `GET …/maps` records the last meta and
  the history the runner lists; the runner's poll sends `{op: record, meta}` for **every** finished run of an
  auto project (P2 sent only cloud ones; the meta now carries `cloud` and `duration_s`, and brain-assist
  records on the key only when `cloud` is true).
- **Over budget = no cloud run.** A project whose budget state is `over` or `paused` (§106.3: a monthly
  limit reached, with or without the hard stop) gets no cloud run; the run goes to the local model instead:
  - «Genera / Aggiorna» with `model: cloud` → the job is queued local with `cloud_fallback:
    budget.project_over|budget.project_paused` (runner `POST /maps/jobs` takes `cloud_fallback`), and the
    answer's `run` says so (`run.cloud_fallback`);
  - the automatic refresh: the runner's `check` gets `402 budget.project_over|paused` and falls back with that
    reason in `meta.cloud_fallback` (§181.15).
  - A **local** run is never held back by the project's budget, hard stop included: it is the fallback, and
    its use is still counted.
- **`GET …/maps` adds `budget`**: `{tokens, input, output, amount, currency, seconds, runs, month,
  cloud_blocked}` — this month's maps use of the project (`work_budget.source_month`), and the refusal code a
  cloud run would get now (null = none). The project's «Budget» card (§106.3) counts `maps` in `by_source` and
  in `attribution.sources`.

**Web** (it/en): the Mappe tab shows «Mappe di questo mese, a carico del budget del progetto: N esecuzioni ·
token · durata · importo» once a run is recorded, the note «il progetto ha superato il budget mensile: le
esecuzioni cloud vanno sul modello locale» while `cloud_blocked`, why a map's cloud run went local
(`meta.cloud_fallback`: the project's budget, the key's budget, the model gone, the local policy, the check
unreachable), and a «in coda con il modello locale» toast when «Genera» fell back. `mapsBudgetView`,
`mapsFallback` in `js/work/model.js`.

**ERI Chat and ERI Brain (Android)**, parity with the web, in the shared pane of §188.5
(`:core:onboarding` `ui/maps/CodeMapsPane`, parsing and client in `:core:network` `shared/work/CodeMaps.kt`):
- «Aggiornamento automatico»: the switch (`PUT …/maps/auto`, only with `can_auto`, i.e. the code permission),
  and, when on, «Con Claude Haiku (cloud)» while the space's key is available; the state below it (on with the
  local / cloud model, the next run's time or «la prima mappa automatica si fa di notte», what started the
  last run, a poll error) or, off, when it would run.
- The project's «solo locale» for owners/admins is §188.5's switch (unchanged).
- The month's spend and the over-budget note, and why the map went local, as on the web.
- `CodeMaps.parseAuto`, `parseBudget`, `autoBody`; `CodeMapsApi.setAuto`.

**Tests.** brain-assist `test_code_maps.py`: every finished run charged once (local, with the history; input +
output without cache reads; seconds; person), the tab's `budget`; a project over its budget runs a cloud
request locally with the reason, a local run is never refused; the runner's `check` gets `402
budget.project_over`, a local run's `record` goes on the project and not on the key. code-runner: the poll
records every finished run once; `POST /maps/jobs` keeps `cloud_fallback` into meta. Dashboard
`code-maps.test.mjs`: `mapsBudgetView`, `mapsFallback`, the wiring, the strings. `:core:network`
`CodeMapsTest`: auto and budget parsing, the auto body.

### 181.17 P4 as built: Archify on demand (branch `feat/code-maps-archify`)

Decision 5 (§181.11): on demand only, no Chromium in the generation image — `finalize` (whose last gate is
a real-browser check) is not used; the runner checks the result itself and the receipt says the browser gate
did not run.

**The tool in the image.** `code-sandbox` fetches Archify **3.2.0** (the latest release, commit `208acba`) by
SHA, checks it, and checks the **SHA-256 of its whole skill folder** (every file's hash, sorted by path:
Archify ships no `CHECKSUMS` file), then keeps the folder at `/opt/eri/maps/archify`. `ARCHIFY_COMMIT` in
`code_runner/maps_archify.py` must equal the Dockerfile's (a test). `ARCHIFY_UPDATE_CHECK_DISABLED=1` is set
in the image and in every run. The pinned release is **MIT**: the project moved to Apache-2.0 on 2026-10-25,
after its last release, keeping the earlier MIT grants. `THIRD_PARTY_NOTICES.md` lists it, with JetBrains Mono
(OFL-1.1, inlined into every diagram) and the Simple Icons brand-mark data.

**code-runner** (`code_runner/maps_archify.py`; the queue in `maps.py`):
- **A job of the maps queue**, `tool: archify`, `kind: diagram`: `POST /maps/jobs` takes `question` (3–500
  characters, one line) and `diagram` (one of the ten native types, `''` = the agent chooses with the skill's
  Type router; never `explainer`). The same sandbox as Floorplan: the scratch copy of the default branch's
  head, the maps network checked internal, LLM egress only, the session hardening, Pi headless with
  `--skill /opt/eri/maps/archify`. One diagram job per project at a time, beside the map's
  (`has_job(…, tool)`); `CODE_MAPS_ARCHIFY_MAX` (50) diagrams per project (`409 maps.diagrams_full`).
- **The task** (English, fixed): the question as **data**, «repository-backed native diagram» (read the
  skill's repository-authoring reference, pin source evidence, `--repo-root /work`), the type or the choice,
  work only in `/work/.eri-diagram/` (`candidate.json`, `meta.output` `.eri-diagram/diagram.html`), **never
  `finalize`, browser-check, visual-check, preview, open, export**: `deliver` then `check
  --require-provenance`, repair within the skill's limit; every text in the run's language; a short report.
- **Limits**: `CODE_MAPS_ARCHIFY_TIMEOUT_S` (2700) and `CODE_MAPS_ARCHIFY_MAX_TOKENS` (800,000).
- **The runner's own checks**, in order: HEAD not moved; nothing changed outside `.eri-diagram/`; the three
  files are regular files; `candidate.json` is a dict whose `diagram_type` is native; the delivery receipt's
  command is `deliver`, its type the candidate's, its `specification.sha256` the candidate's and its
  `artifact.sha256` the page's, both **hashed by the runner**; then `archify check --require-provenance
  --json` again in a **second container** of the same image with `--network none` and the scratch copy
  read-only (`check_argv`), which must pass. Errors: `no_diagram`, `bad_candidate`, `provenance`,
  `check_failed`, plus the map's `timeout`, `token_cap`, `head_moved`, `outside_changes`, `engine_failed`.
  The orphan reconcile spares the check container (`owns`).
- **Store** `archify/<slug>/` of the project: `diagram.html`, `candidate.json` (the JSON IR),
  `delivery.json`, `receipt.json` (`gates {validate, deliver, provenance: pass, check {status, checks,
  failed}, browser_check {status: not_run, reason}}`, the two hashes, `verified_by: code-runner`) and
  `meta.json` (`slug, title, type, question, asked_type, tool_commit, tool_version, commit, branch,
  generated_at, model, cloud, kind: diagram, language, llm_calls, input/output/cache tokens, duration_s,
  html_bytes, browser_check: not_run, requested_by, job_id, cloud_fallback?, summary`). The slug comes from the
  title (ASCII, at most 40 characters, `-2`, `-3`… when taken). Only those five files are kept.
- **Status**: `status-archify.json` (the map's `status.json` is untouched), failed at a restart like the map's.
- **Routes**: `GET /maps/{space}/{project}` adds `archify_status` (with the queue position), `diagrams`
  (newest first) and `archify_max`; `GET …/file?path=archify/<slug>/<file>`; `DELETE
  /maps/{space}/{project}/archify/{slug}`; settings accept `diagram_model: local|cloud`.
- **The project's budget**: the queue now sends every finished run, map or diagram, to brain-assist at once
  (`on_done` → `{op: record}`); the tab's next read records it too (idempotent, §181.16).

**brain-assist** (`assist/code_maps.py`, `assist/tools/code_diagram.py`):

| Route | Who | |
|---|---|---|
| `POST /v1/app/spaces/{sid}/projects/{pid}/maps/archify` `{question, type?, model?: local\|cloud, language?}` | code permission, the person's own client (`require_code`) | the project's folder (`422 maps.no_local_repo`) → `POST /maps/jobs`; `422 maps.bad_question\|bad_type\|bad_model\|bad_language`. Model: the person's choice, else the project's `diagram_model` (default local); an explicit choice is remembered. Cloud = the space's Claude BYOK model (`maps.cloud_no_key`, `maps.cloud_policy` when asked explicitly; a remembered cloud choice that is no longer possible runs local with `cloud_fallback: policy\|models.unavailable`); the project over its budget → local with `cloud_fallback`; the key's budget → 402 |
| `GET …/maps` | readers | adds `diagrams` (public fields, no agent report, no job id), `diagram_status`, `can_draw`, `diagram_types`, `diagram_model`, `diagrams_max`; every listed diagram is charged to the project once |
| `GET …/maps/archify/{slug}` | readers | `{meta, receipt, ir}` |
| `GET …/maps/archify/{slug}/view` | readers (the space from the path) | the stored page with the artifacts' `html` policy (as the map's view) |
| `DELETE …/maps/archify/{slug}` | code permission | |

- **Chat tools**, offered like `code_architecture` (a work space where the person may use ERI Code, chat
  clients, after the other tools; in `SPACE_TOOLS`): `project_diagram {project, question, type?}` queues one
  diagram through the same `draw` and returns at once («5–15 minutes, it appears in the Mappe tab»);
  `project_diagrams {project, slug?}` lists the diagrams (a markdown table) or reads one from its **JSON IR
  without layout and styling**, wrapped as untrusted (§39), to be cited as `archify:<slug>`. The `progetto`
  pack of §181.7 does not exist yet (P3): until then these two follow `code_architecture`.
- nginx lets `maps/archify`, `maps/archify/<slug>` and `maps/archify/<slug>/view` through.

**Web** (it/en): a «Diagrammi (Archify)» card under the map: the job (queued / running with the question and
the model calls / «Controllo del diagramma…» / failed with the reason), each diagram (title, type, commit,
model, the question, why it went local) with «Mostra» (the page in an iframe `sandbox="allow-scripts"`
without `allow-same-origin`), «Apri», «Elimina» (code permission); «Nuovo diagramma» (code permission): the
question, the type («Lascia scegliere ad Archify» or one of ten), local or the space's Claude model (default
the project's last choice), the language, «Disegna». `diagramsState`, `diagramBody`, `diagramViewUrl` in
`js/work/model.js`; `W.mapsDiagram`, `W.mapsDiagramDelete`.

**ERI Chat and ERI Brain (Android)**: the same card in the shared Mappe pane (§188.5, `:core:onboarding`
`ui/maps/CodeMapsPane`) — the job, the list with «Apri» (the page in each app's locked WebView, now titled
with the diagram's title: the pane's `viewer` takes `(html, title, onClose)`) and «Elimina», «Nuovo diagramma»
with the question, the type chips, the model and the language. `CodeMaps.parseDiagrams`, `parseDiagramJob`,
`diagramBody`; `CodeMapsApi.diagramHtml`, `newDiagram`, `deleteDiagram` (`:core:network`).

**Tests.** code-runner `test_maps_archify.py`: the argv (skill, update check off), the task, the check
container (no network, read-only), questions, types, slugs; a whole job verified, checked and stored with its
receipt, the map untouched, a second diagram with its own slug, `on_done`; a tampered receipt, a non-native
type, nothing delivered, a failed check, a change outside the folder → nothing stored; one diagram job per
project beside the map, the cap; the token cap; the restart; the reconcile; the API (queue, list, file,
delete); the pinned commit and hash in the Dockerfile and the notice. brain-assist `test_code_maps.py`: the
tab's list and its budget record, the route (folder, validation, code permission), the model (Haiku, the
remembered choice, the local policy, the project's budget), the IR and the sandboxed page, delete;
`test_code_diagram_tool.py`: the offer, draw through the tab's rules, list and read (layout stripped,
untrusted). Dashboard `code-maps.test.mjs`; `:core:network` `CodeMapsTest`.

**Test run (2026-11-09, at night, once).** This public repository (commit `6bd27b5`), the branch's runner code
driving the real sandbox (an image with the Archify layer above, built locally), the real egress proxy (it
yields to chat and voice turns), the local model `eri-nothink` (`qwen38-27b`), the GPU otherwise idle. Question:
«Disegna il flusso di un turno vocale di ERI: dalla voce dell'utente nell'app Android fino alla risposta
parlata (STT, orchestratore, strumenti, TTS)», type left to Archify.

| | |
|---|---|
| Wall time | **11.3 min** (676 s) |
| Model calls | 84 (114 tool calls) |
| Tokens | input 132k not cached + 4.0 M cache reads, output **20k** |
| Result | a `sequence`: 10 participants, 22 messages, 5 segments, 4 cards, 836 KB page; deliver, provenance and the runner's `check` (9 checks) pass, browser gate `not_run` |

Quality: correct and specific, in Italian («frame PCM16 (16 kHz) + audio_end, dopo l'endpointing Silero»,
«WAV → transcribe_speech (Whisper, contesto it)», `device_action` → `resume_turn`, «speech_stream (PCM 24
kHz)», barge-in). Every participant carries source evidence with line ranges that match the code
(`llm.py:341` is `transcribe_speech`). The report says what it left out (the offline branch, partial
transcripts). Two fixes folded in: the agent **invented a forge URL** for `meta.repository` (the scratch copy
has no remote) — the task now gives `{"url": "local", "link_mode": "local-only", "revision": <commit>}`;
the slug was cut inside a word — it is now cut at a word.

**Not in P4.** A browser gate (decision 5); explainer pages; deep links into a diagram (`#focus=`) from the
chat's citations; the diagrams in ERI Code sessions' `/eri/maps` line (the folder is mounted, the context
line names only Floorplan); the `progetto` pack (P3).

