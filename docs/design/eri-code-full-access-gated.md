# Design: ERI Code — full access, gated

Status: **implemented** (2026-10-17, branch `feat/eri-code-full-access`; SPEC §83, ADR 0005)
Related: SPEC §25 (ERI Code), §25.6 (policy), §25.9 (egress), §27.8 (read-only), ADR 0004

## Goal

Make the ERI Code sandbox as capable as Pi Web — network, full tool set,
MCP (brain, coding, agentmemory, codegraph, context7), memory, GitHub —
while staying **strictly safer than Pi Web**: every risky action still
requires a phone approval. A prompt-injected agent gets capability, not
autonomy: it can read and search freely, but anything that changes state
or moves data out is gated behind the owner's command.

Pi Web today approves nothing. ERI Code full-access approves the risky
side. That is the product difference, and it is what the owner asked for.

## Invariants (unchanged)

- One container per running prompt; read-only root FS; tmpfs `/tmp` + `$HOME`;
  `--cap-drop ALL`, `no-new-privileges`; no Docker socket in the sandbox.
- No secrets in the environment. Tokens live in files, in the per-session
  agent dir (the existing egress-token pattern).
- Loop guard and budgets (§25.7) unchanged.
- `gate.ts` stays fail-closed: no answer = blocked.
- The brain-assist session API, the Android/web clients and the dashboard
  are unchanged. The runner's `finish {action: pr|publish}` flow keeps
  working; the agent may now also push directly (with approval).

## Phases — order matters: policy before network

The sandbox must never be internet-connected before the gates exist.
Phase 1 is testable on today's internal network.

### 1. Risk policy — the new matrix (`code_runner/policy.py`, `code-sandbox/gate.ts`)

Replaces the §25.6 table.

**deny — always, even with approval:**

- docker/podman/nsenter/mount, sudo/su, ssh/scp/rsync, docker.sock (as today)
- write/edit outside `/work` + `/tmp`; into `.git/` (as today)
- **reading credential files**: the agent-dir token files (egress, runner,
  GH, MCP), `.env`, `mcp-adapter.json`. The LLM never needs to see them —
  the MCP adapter reads its config itself, which is not a tool call and
  is not gated. This kills the `cat <token>` exfiltration path.

**ask — phone approval:**

- git remote ops: push/fetch/pull/clone/remote/submodule
- `gh` (anything)
- `git reset --hard`, `git clean -f`, `git rebase`
  (`git commit` moves to allow: local, harmless, keeps normal flow fast)
- `rm` outside `/work`
- package installs: pip/npm/etc. (supply chain)
- bash commands that send data out: `curl`/`wget`/`nc` with arbitrary
  targets (the built-in web tools below are *not* bash)
- MCP write tools: every non-GET tool of `eri-brain` and
  `eri-coding` — add/update/delete memory, journal entries, tasks,
  notes, contacts, projects, `log_coding_session`, `save_project_doc`.
  A read (search/get/list/query/recall/explore) is allow.

**allow — no approval:**

- read/grep/edit inside `/work`, pytest, ruff
- local git: status/diff/log/branch/checkout/commit
- `web_search`, `fetch_content` (inherently read-only by nature —
  same exposure Claude Code and Pi Web already accept on the read side)
- MCP read tools (search_*, get_*, list_*, query_graph, explain_node,
  path_between, affected_by, memory_search/recall, slot_get, …)
- read-only shell commands via the existing classifier `code_runner/readonly.py`
  (ADR 0004): extend its use from host tools to sandbox bash. Same
  fail-closed rule: anything unparseable = ask, never auto-allow.

**Permission modes** (§25.17) are reused as-is: `ask` stays the default;
`auto` auto-approves only what `readonly.py` proves read-only; `bypass`
stays opt-in and is never offered in work spaces (existing rule).

Tests: a table in `tests/test_policy.py` in the style of
`tests/test_readonly.py` — commands that must pass and ones that must
still ask.

### 2. Scoped credentials

- **GitHub**: fine-grained token, read+write on the target repo only,
  no account scope (created in GitHub settings — owner action, 5 min).
  Stored in the code-runner secrets dir (600) and read by the **runner
  only**: an approved `git push` is performed by the runner (session branch,
  own origin). *Superseded 2026-10-18 (review, ADR 0005 §9): the first
  version mounted it into the agent dir behind regex denies.*
- **MCP**: a dedicated ERI-Code bearer token (separate from Pi Web's,
  same scopes), read by the **egress proxy only**, which adds it to the
  sandbox's `/mcp/<server>` calls; the sandbox holds its session token.
- The regex denies on the agent dir remain as an extra layer, not a boundary.

### 3. Network

- `docker-compose.yml`: the `code-sandbox` network loses `internal: true`.
  It stays a dedicated bridge: no published ports, not attached to
  `librechat-network` or any other service network, so the agent's
  world is internet + its own peers only.
- `code_runner/sandbox.py`: the startup check changes from
  "network must be internal" to "network must be exactly
  `CODE_SANDBOX_NETWORK`" (keeps the guard against misconfiguration,
  drops the isolation guarantee — which the policy matrix now carries).
- `POST /selftest/egress` (§25.9): rewritten — the sandbox must reach
  the egress LLM **and** a public endpoint; both reported.
- Middle tier (not in the base plan): a domain allowlist in code-egress
  if the owner later wants less than full internet.

### 4. Full tool set + MCP + memory + context

- `code_runner/engine.py` (the `--tools` flag, line ~149): dropped. Pi
  starts with its default tool set — read, bash, edit, write, grep,
  find, ls **plus** web_search, fetch_content, get_search_content,
  worker tools, todo, ask_user_question — same as Pi Web.
- Per-session agent dir gains (from a new ro-mounted runner config dir,
  env `CODE_PI_AGENT_DIR`):
  - `mcp-adapter.json` — eri-brain (8767), eri-coding (8768),
    agentmemory (npx, `AGENTMEMORY_URL=http://192.0.2.10:3111`),
    codegraph, context7 — same server list Pi Web uses.
  - `AGENTS.md` — the global server context Pi Web reads, so ERI Code
    knows the machine too.
- `PI_OFFLINE=1` off (keeps `PI_SKIP_VERSION_CHECK=1` to avoid chatter).

### 5. Spec, ADR, tests, deploy

- **ADR 0005**: "ERI Code full access, approval-gated" — records the
  trade-off: capability parity with Pi Web in exchange for moving the
  security boundary from "no network, no credentials" to "network +
  credentials, everything risky gated".
- **SPEC**: new top-level section (next free number — grep headings
  before picking; last seen §82) describing the matrix, the credential
  model and the selftest change; amend §25.3 (env/tools), §25.6 (matrix),
  §25.9 (egress verified) in the same PR.
- Tests: policy matrix table, readonly extension, selftest, sandbox
  start on the non-internal network (the runner still refuses the wrong
  network).
- Deploy: host compose change with the usual `.bak-<date>-<tag>` backup;
  end-to-end session on `second-brain`: `web_search` works, brain MCP
  works, `git push` asks the phone, `cat <token file>` is denied.

## Estimates

| Phase | Work |
|---|---|
| 1 policy matrix + tests | 1.5–2 h |
| 2 credentials | 1 h |
| 3 network + selftest | 0.5–1 h |
| 4 tools + MCP + context | 1–2 h |
| 5 spec/ADR/tests/deploy | 1–2 h |

Total ~5–8 h over 2–3 sessions. Natural PR split: 1+2, then 3+4, then 5.

## Implementation notes (2026-10-17)

- `codegraph` **is** wired into the sandbox as a local stdio server (the
  `@colbymchenry/codegraph` npm package, locked in `tools/package.json`, symlinked
  in the Dockerfile): `codegraph_explore` over the session workspace, plus the CLI
  (`init`/`index`/`sync`) to build the graph of the project being worked on.
- The static context dir is `CODE_PI_EXTRA_DIR` (flat, text, readable); files in it
  can never overwrite engine-owned files.
- The legacy regime passes `--no-mcp` explicitly: a stray adapter file can never
  enable MCP there.
- Unknown tool: **ask** in full access (open default toolset → fail-closed), pass
  in the legacy regime (closed allowlist).
- The regime guard is two-way: default demands an internal network, full access
  demands a non-internal one — both refuse to start otherwise.
- ERI skills needed no work: they already flow per session (SPEC §42.10,
  `write_skills` → `eri-skills/`, loaded on request, chosen by the person in the app).
- The `code-sandbox` network lives in the **host** compose (not the repo's
  `docker-compose.yml`), so the §83.6 deploy step is a host-side edit; the repo
  carries the policy, the code and the docs.
- Read-only auto-approval (ADR 0004) applies to every scope, including external:
  a provably read-only `curl` GET has no more privilege than `fetch_content`.

## Codex review hardening (2026-10-17)

A read-only Codex pass over the diff found the real bypass classes. All of them
are now closed in code + tests (ADR 0005 §8, SPEC §83):

- `gate.ts` forwarded a **clipped** bash command to the policy while Pi ran the
  full one — a payload past the cut could never be inspected. Bash is now
  forwarded unclipped; only non-bash string args are capped (64 KiB + marker).
- **Inline interpreter code** (`python3 -c`, `node -e/--eval`) and **one-shot
  runners** (`npx`/`bunx`/`pnpm dlx`) can exfiltrate without any named network
  tool → now ask (external in full access, workspace in the default regime).
- **Git remote ops in any flag form** (`git -C x push`, `git --git-dir=… pull`) →
  ask; the local `git stash push` is excluded and stays allow.
- **Any bash reference to the agent dir** (not just writes) is now denied — the
  dir holds the session config and every credential, and `cat`/`glob`/`cd` all
  reach them. The agent's own `read` tool keeps a narrow allowlist (AGENTS.md,
  `eri-skills/`); `grep` of the agent dir is denied.
- **MCP write-verb precedence**: a write verb anywhere in the tool name wins over
  a read verb (`delete_search_history` is a delete). Unknown or missing `mcp`
  gateway actions are now ask (fail closed), not allow.
- **Read tools path-gated**: in full access a `read` outside the workspace is a
  phone tap; `grep`/`find`/`ls` stay allow (workspace-internal sandbox in the
  default regime keeps pass-through).
- ~~GitHub token out of the visible gitconfig into a `.git-creds` file~~ —
  superseded by the 2026-10-18 review: no GitHub credential in the sandbox.
- **MCP servers pinned** (`agentmemory`, `context7` locked in `tools/package.json`,
  run from `node_modules`); a lazy start never `npx -y` an unpinned package next
  to the session's credential files.
- **Owner guard**: `CODE_FULL_ACCESS_OWNER` (default `owner`) — a full-access
  session of another profile is refused (403) before anything is written.

## Accepted risks (to be written in the ADR)

- An approved `curl <url>` can exfiltrate data — but the approval card
  shows the exact command, so the owner sees the destination before
  tapping. The gate is the control; the card is the audit.
- ~~MCP tokens sit in the agent dir~~ — superseded (2026-10-18): the bearer
  lives in the egress proxy; the session token can still reach the MCP
  servers through it (ADR 0005, residual risks).
- Private data + open internet: after a private read, fetches and network
  commands ask the phone (ADR 0005 §9).
- `web_search`/`fetch_content` on arbitrary public pages is a
  read-side injection surface — identical to Pi Web and Claude Code.
  The write side stays gated, which is where the damage lives.

All three are recorded in ADR 0005.
