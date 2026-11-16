## 28. ERI Code — project catalog, clone sessions and code graph (2026-10-10)

`GET /v1/code/catalog` is the single picker source. It joins top-level local
projects with their normalized remotes, configured GitHub/Forgejo connections
and the read-only code-graph index. A row has a stable `identity` (graph/repo
slug), badges `local`, `github`, `forgejo`, `graph`, and matching push targets;
the catalog never returns forge credentials. Forge hosts may have LAN/public
aliases through `CODE_FORGE_HOST_ALIASES`.

`POST /v1/code/sessions` accepts `mode: clone` with a selected connection,
`repo_owner` and `repo_name`. The runner clones under `CODE_ROOT` as 99:100,
passes the connection token only through that one `GIT_CONFIG_*` environment,
then removes credentials from `origin` and cuts the normal session worktree.
Existing worktree sessions can request `fetch: true`; failures are explicit in
the session event and never reported as a successful refresh.

At start, the context contains the graph overview and task-relevant graph
query when available. Sandboxes expose read-only `graph_query`,
`graph_explain`, `graph_affected`, `graph_path`, `graph_report`, `graph_repos`
and `coding_sessions`; each goes through `ctx.ui.input("eri.graph", ...)` to
the runner, which alone calls eri-coding-mcp with its file-held token. The
runner records graph/clone/fetch events; closing a session keeps the existing
coding-journal summary flow.

ERI deployment verified on 2026-10-10: brain-assist and code-runner use
`CODE_GRAPH_MCP_URL=http://eri-coding-mcp:8766/mcp`, each with a read-only
`CODE_GRAPH_MCP_TOKEN_FILE` mount. brain-assist also sets the matching
`CODE_MEMORY_MCP_URL` and `CODE_MEMORY_MCP_TOKEN_FILE`. The dedicated service
token is scoped to `alice`, expires after 90 days, and never enters the
sandbox or source control. The MCP reads graph indexes and repository mirrors
from the second-brain data directory (avoiding FUSE user shares per the `unraid`
profile's tool hints). Live checks returned
12 indexed repositories, graph queries and previous coding sessions. A
missing `GRAPH_REPORT.md` remains an explicit absence, not an invented report.

### 28.5 Enter first, write after: empty sessions (2026-10-11)

Before: «New session» asked for mode, project, models, check **and the task** on one form;
nothing existed until the prompt was written. Now, Claude Code style: **project → source →
inside the session, environment ready → first message.**

- **API.** `POST /v1/code/sessions` accepts an empty (or missing) `task`. brain-assist titles
  the session after the project (`path`, `slug` or `owner/repo`), creates its `code`
  conversation **without** a user message (`title_source: none`) and stores
  `first_context = {mode, path, graph_repo}`; the runner gets `task: ""`, `title: ""`.
  The session is returned with `awaiting_first_message: true` (also on GET/list).
- **Runner.** `task: ""` → the workspace is prepared at once (worktree on a branch
  `eri/code/session-<id>`, fresh clone, `fetch` of origin, new folder; `direct` still after
  the phone approval) and **nothing runs**: status `idle`, events `created` (+ `clone` /
  `fetch`). The first `/message` becomes `task` and, when empty, `title`; its optional
  `context`/`context_info` (only honoured before the first run) is written to `context.md`
  and announced with a `context` event, so the first prompt carries the same project block
  a session with a task gets. `public()` exposes `awaiting_first_message`.
- **First message (brain-assist).** While `first_context` is set, `…/message` computes the
  project context for that text (earlier sessions, project notes, code graph query, lessons —
  the task-dependent parts need the text, which is why it is not computed at creation), sends it
  with the message, then clears `first_context`, sets the session title to the message's first
  line and renames the conversation unless the owner renamed it.
- A request **with** a task behaves exactly as before (starts at once).
- **ERI Chat (Android) «Code».** Step 1 «Scegli il progetto»: the catalog (§28.1) with
  badges *sul server · GitHub · Forgejo · grafo del codice*, plus «Clona da GitHub / Forgejo»
  (when a connection exists) and «Nuovo progetto»; an older server without `/v1/code/catalog`
  falls back to `/v1/code/projects`. Step 2 «Da dove arriva il codice»: *Locale · ramo da
  <branch>* (worktree), *GitHub/Forgejo · owner/repo (aggiornato)* (worktree with `fetch` +
  that `connection_id`), *Direttamente nella cartella* (approval), or the clone fields
  (connection, owner, repository) / the new project's name. Mode, models, planner and check
  are folded under «Impostazioni» (defaults shown in one line; an OpenSpec consent is never
  hidden). «Apri la sessione» → the session screen with an «Ambiente pronto» card
  (repo · branch) and the composer hint «Cosa facciamo in questo progetto?».
- **Web chat.** The task field becomes «Primo messaggio (facoltativo)»; empty → «Apri la
  sessione», then the same «Ambiente pronto» note and hint in the session. (The web picker
  still lists the local projects only.)
- ERI Chat's ordinary chats already work this way (an empty chat opens at once; the
  conversation is created with the first message), so nothing changes there.

