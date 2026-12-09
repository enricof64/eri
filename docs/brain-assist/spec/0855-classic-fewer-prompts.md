## 855. ERI Code Classic asks less: the session's own work is free (2026-12-10, branch `feat/classic-fewer-prompts`)

**Why.** The owner found Classic asking «every 2-3 actions», also in plain use. The approvals of the 19 sessions the runner still has (189 asks) say where they came from:
**51 (27 %)** were the **exfiltration guard** after a private read (§83.2), **131 (69 %)** were commands and writes **on the server** (`host_exec`/`host_write`), 7 were the sandbox's own
installs, network tools and git remotes. In the two longest developer sessions (1 550 and 1 890 tool calls) **34 of 36 asks were the guard**, and what armed it in both was a **`host_ls`** (a directory listing on the server, two calls each; in one also
`coding_sessions` and `project_artifacts`): from then on every `pip install`, `python3 -c`, `curl` or `git fetch` asked. So the biggest lever is not a longer free list but **what arms the guard**.

### 855.1 The rule

Classic (and Plan once its plan is approved, which asks like Classic) does **without asking** what stays in the session's own sandbox or worktree and what can be undone; everything that leaves it, touches a shared or
production system, publishes, merges, spends or is hard to reverse **still asks**. Four new risk categories (`asklist.py`) are free in every mode, and `git_rewrite` joins `local` in Classic's free set (`CLASSIC_FREE`):

| Category | What | Before | Now (Classic) |
|---|---|---|---|
| `sandbox_local` | `pip/npm… install`, `npx`, `python3 -c`/`node -e` **in the sandbox** (its own filesystem; the registries through the egress proxy) | ask | **free** |
| `net_read` | one `curl`/`wget` GET (no body, upload, method, proxy, redirection or chaining) to a host the owner knows (forges, registries, `CODE_KNOWN_HOSTS`) | ask | **free** |
| `forge_read` | `gh pr|issue|run|release|workflow|repo view|list|status|diff|checks|watch`, `gh auth status` | ask | **free** |
| `host_own` | a server command or write **inside the session's own worktree**: tests, build, lint, format (`pytest`, `python3 -m pytest|ruff|black|mypy`, `npm test|run build|lint|format…`, `go`, `cargo`, `make test|build|lint`), `git status/diff/log/add/commit`; a file under the worktree | ask | **free** |
| `git_rewrite` | `git reset --hard`, `clean -f`, `rebase`, `checkout --` in the worktree (**the worktree is snapshotted first**; the summary lists it with its snapshot) | ask | **free** |

`host_own` is judged by the strict shell tokenizer of the read-only classifier: the whole command must be understood, each simple command a listed toolchain call, every path (and the working directory and every redirection) inside the worktree
after normalisation, nothing substituted, assigned or run through a shell; a symlink that leads out of the worktree, `.git`, `.env`, `/boot` and anything else fall back to asking. code-hostd re-checks the approval id as for Semi-auto (plain exec/write only).

**Still asks in Classic, unchanged:** push (any branch), force push, merge, anything on the server outside the worktree (`docker`, services, `systemctl`, databases, `/boot`, other projects, writes to host paths, unchecked scripts), a delete outside the workspace,
MCP writes and outbound writes (`gh pr merge`, `gh api`, `curl -X POST`/`-d`, `npm publish`), child agents, unknown tools, a read of a protected path (secrets), a read outside the workspace, an unknown host after a private read, **and every outbound request after a private read** (the guard itself).
The secret scan, the deny list (`docker`, `sudo`, `ssh`…), protected paths, remote-machine rules, the approval limits, Semi-auto and Full-auto semantics are untouched.

### 855.2 What arms the guard

The guard arms when the session reads the owner's private data (§83.2). Two reads no longer arm it (runner side, `autorules.code_context_read`; `policy.py`, shared with the CLI, is unchanged):
**code context** (the coding MCP's `query_graph`, `explain_node`, `path_between`, `affected_by`, `get_graph_report`, `architecture_diagram`, `list_repos`, `search_offline_docs`, `read_offline_doc`, `how_this_works`: the project's own code and public docs)
and a **`host_ls` listing of a folder the read denylist does not cover** (names, no content). The sessions journal, tickets, work context, the brain, agentmemory, `host_read`, `host_exec`, artifacts and a listing of a denied path still arm it,
and after a private read Classic asks for every outbound request exactly as before. **Open decision for the owner:** any `host_read` or read-only `host_exec` also arms it today; not changed here because it is a security trade, not a classification.
`CODE_CLASSIC_RELAXED=0` restores everything Classic asked before (all of this section) without a redeploy of anything else.

### 855.3 Crews

A crew member at `classic` still **waits for a person after its output** (§854.11: the level classic implies the human gate); that is about review, not about tool approvals, and is unchanged. What changes is that a coding member at `classic` stops asking the phone for each test run or install while it works.

### 855.4 Prompts saved (real data, 2026-12-10; aggregated, no content)

- Of the 189 asks in the 19 sessions, **0 of the server asks** would be freed by `host_own` (they were `docker exec`, scripts the checker cannot see through, other projects: server administration, still asked by design; the events do not record the working directory, so this is a lower bound).
- The two long developer sessions: before, **36 asks in 3 440 tool calls (one every ~96)**. With §855.2, the **12 asks of the first session** (armed only by `host_ls`) disappear; of the second (22 guard asks, armed by `host_ls` and by `coding_sessions`/`project_artifacts`) a part remains until the `coding_sessions` read is
  also judged. So **at least 12 of 36 (a third), up to 34 of 36** depending on that second read; what is left is the asks that really leave the worktree (`enable_host_tools`, push, merge, unknown hosts).
- Sessions that only edit and test in the sandbox ask nothing new; the free categories matter once a session installs, runs inline code, reads a forge or rewrites history.

### 855.5 Tests

`code-runner/tests/test_code_modes_matrix.py`: the mode × rule matrix (new rows for each free rule and for what still asks), the ask lists (Classic = every category but `CLASSIC_FREE`; Plan unchanged; Semi-/Full-auto unchanged), the host-own helpers (good and bad commands, paths, symlink), the server flow in Classic (own work free with the signed id, the rest asks), the snapshot before a history rewrite, the never-relaxed list, and the guard (the graph does not arm it, the brain does; after a private read Classic still asks).
