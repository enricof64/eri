## 83. ERI Code full access: internet, GitHub and MCP, gated by phone approval (2026-10-17, branch `feat/eri-code-full-access`)

Owner ticket: ERI Code (Pi in `code-sandbox`) could not reach the internet and had no
GitHub token, so it could not finish work that Pi Web finishes routinely. The requirement:
**the same capability as Pi Web, strictly safer than it** — Pi Web approves nothing, ERI
Code full access puts every risky action behind a phone approval. A prompt-injected agent
gets capability, not autonomy. ADR 0005 records the trade-off.

### 83.1 Two regimes, one runner

`CODE_FULL_ACCESS` (0/1) selects the regime; everything else in §25 stays.

| | default (0) | full access (1) |
|---|---|---|
| sandbox network | Docker **internal** (§25.9) | dedicated bridge, **not** internal |
| tool set | closed allowlist, `--no-mcp` | Pi default toolset + `graph_*` (+ `host_*` when host tools are enabled) |
| credentials in the sandbox | egress token only | egress token only (+ `mcp` claim): the GitHub token stays in the runner, the MCP bearer in the egress proxy (§83.3) |
| MCP | none | `eri-brain`, `eri-coding`, `agentmemory`, `context7` |
| unknown tool | passes (the allowlist is closed) | **ask** (the default toolset is open: fail-closed) |

The runner refuses the wrong regime in both directions (`sandbox.network_ok`): the default
regime demands an internal network, full access demands a non-internal one. Misconfiguration
refuses to start — it never starts with an open network and the old policy.

### 83.2 The risk matrix (replaces §25.6 in full access)

| Decision | Rules |
|---|---|
| deny | docker/podman/nsenter/mount, sudo/su, ssh/scp/rsync, docker.sock, write/edit outside `/work`+`/tmp`, **reads of agent-dir config files** (`models.json`, `mcp-adapter.json`, a `token` in the name — **agent dir only**: `src/token.ts` in the workspace is ordinary code), **any bash reference to the agent dir** (read, write, glob, bare dir, `cd` + relative name). These two rules are an **extra layer, not a boundary**: the agent controls the shell and a regex over a command line can always be dodged (`base64`, variables, a script file). They are safe to lose because the agent dir holds no real credential (§83.3) |
| ask (phone) | **`git push`** (in full access performed by the runner after the tap, §83.3), **git remote ops in any form** (the verb may follow flags: `git -C x push`, `git --git-dir=… pull`; local `git stash push` stays allow), `gh`, `git reset --hard`/`clean -f`/`rebase`, package installs, **inline interpreter code** (`python3 -c`, `node -e/--eval`, … — it can network without a named tool), **one-shot package runners** (`npx`, `bunx`, `pnpm dlx`), network-sending bash (curl/wget/nc…), `rm` outside the workspace, **MCP write tools and unknown MCP calls**, `pi-worker*` (autonomous child agents), `agent_send`/`agent_request` (mesh) |
| allow | read/grep/find/ls inside `/work`+`/tmp` (in full access a `read` of ANY other path is a phone tap, and `grep` of the agent dir is denied), local git (**including `git commit`**; push stays ask), pytest, ruff (all free until a private read; after one, anything that runs workspace code asks, §138.5), the built-in web read tools (`web_search`, `fetch_content`, `source_check`, `get_search_content`), `todo`, `ask_user_question`, `list_peers`, **MCP read tools**, provably read-only bash (`code_runner/readonly.py`, ADR 0004 — auto-approved in every scope, including external) |

MCP classification: direct tools are `<server>_<tool>`; the name is split on `[_-]` and a
**write verb in ANY segment disqualifies** (`delete_search_history` is a delete, not a
search), then a read verb segment (search, list, get, query, explain, recall, …) allows,
anything else asks. The `mcp` gateway tool inspects `args` (call → classify by tool name;
install/auth → ask; search/describe/status/instructions → allow; **a missing or unknown
action asks — fail closed**); `mcp__<server>` namespace proxies inspect `args.tool`
(missing → ask). `codegraph` runs as a **local stdio server of the sandbox image** (the
same `@colbymchenry/codegraph` package the host runs): its single tool `codegraph_explore`
is a read (allow), and the CLI (`codegraph init/index/sync` on the workspace) builds the
graph of the project the agent is working in, no host pre-indexing needed.

**Private data + open internet (exfiltration guard).** With full access, reading the
owner's private data and sending data to an arbitrary URL would both be tap-free, so an
instruction injected by a web page could chain them. The runner therefore keeps a
per-session flag `meta.private_read`, set the first time an allowed (or approved) call
returns private data: an MCP call to `eri-brain`, `eri-coding` or `agentmemory` (an
MCP call whose server cannot be determined counts — fail closed; gateway metadata like
`mcp search` does not) and every `host_*` tool. Workspace files, `context7` and `codegraph`
do not set it. **Until the flag is set** research is tap-free: `web_search`,
`fetch_content`, `source_check`, MCP reads. **After it is set**, every outbound request
that can carry data asks the phone and is **never auto-approved as read-only**:
`fetch_content` and `source_check` (arbitrary URL), and the bash network family (network
tools, inline interpreter code, one-shot runners, installs, git remote, `gh`, publish).
The approval card shows the reason: `<rule>: this session has read private data
(exfiltration guard)`. `web_search` asks too (its query is an outbound channel; amended 2026-12-02,
V2-C2) and so does any bash command that is not provably local (§138.5). The flag never resets within a
session. Two exits keep the intent without blinding the agent (§138, 2026-11-02): a plain
**public download** (GET/HEAD to a well-known artifact host, `CODE_EXFIL_DOWNLOAD_HOSTS`) keeps
the decision it has without a private read, and the owner may **allow internet for the
session** from the first guarded card («Consenti per la sessione», revocable). A refusal
says «not approved yet / waiting for the owner», never that the network is down.

### 83.3 Credentials stay outside the sandbox

Review of 2026-10-18: the first version wrote the GitHub token and the MCP bearer as files
into the agent dir and kept the agent away from them with regex rules on bash commands.
The agent controls the shell, so that was not a boundary. Now **no real credential is ever
written into the sandbox** (agent dir, env, argv or image); the only secret there is the
session's egress token (short-lived HMAC, valid only at the egress proxy, §25.9).

- **GitHub — the runner pushes.** `CODE_GITHUB_TOKEN_FILE` is read by the runner only (the
  same token as the end-of-session draft PR, §25.10). In full access a bash `git push` (any
  flag form) is an `ask` with `runner=git_push`: the runner first refuses a chained command
  (`git add -A && git push` → "run `git push` as a command of its own", no tap wasted),
  then asks the phone; on approval **the runner** pushes `HEAD` of the session worktree to
  `refs/heads/<session branch>` of the repository's own GitHub origin
  (`workspace.push_branch`, the token in the `GIT_CONFIG_*` env of that one git process —
  forges.py), whatever remote/branch the agent's command named. The sandbox command never
  runs: the agent gets a block whose reason reports the outcome ("Done by the runner…").
  The per-session `gitconfig` (`GIT_CONFIG_GLOBAL`) holds only `safe.directory` and the
  optional `[user]` identity (`CODE_GITHUB_USER_NAME` / `_EMAIL`). Fetch/clone of public
  repositories works unauthenticated over the open network; private ones and `gh` are not
  authenticated inside the sandbox (the draft PR at the end of the session stays the
  runner's `finish pr`).
- **Commits — the runner commits for the agent (worktree sessions).** The sandbox cannot commit in a worktree: the worktree's git dir lives inside the main repository, outside the sandbox, on purpose (write access there would let it change the owner's hooks, config and refs). So a bash `git commit -m "<subject>" [-m "<body>"]`, optionally preceded by `git add <paths> &&` / `git add -A &&` (or `-a` / `-u`), is intercepted by the runner (`autorules.git_commit_request`, `Manager._runner_commit`) and performed there (`workspace.commit_staged`): stage the requested paths (or everything), never `.uploads/`, then privacy-guard on the staged diff and on the message, then `git commit` on the **session branch only** (HEAD must be `refs/heads/<session branch>`, the worktree admin dir must still point at its repository) with the runner's git identity (`CODE_GIT_NAME` / `CODE_GIT_EMAIL`), hooks off. No approval (a local commit on the session branch) in every permission mode except Plan, where it is refused. The agent gets «Done by the runner: committed <sha7> "<subject>" (N files)». Only that grammar is accepted, chained only with `&&`: `--amend`, `--no-verify`, `--fixup`, `--author`, `-F`, `-C`, git global options (`-c`, `-C`, `--git-dir`…), pathspecs on `commit`, `git add --force`, pathspec magic, paths outside the workspace, command substitution / heredocs in the message, other commands in the chain — all refused with the reason (the command never runs, so the deny patterns, which guard what runs, do not apply: a message may say «docker»). A lone `git add <paths>` is recorded and staged by the next commit. **Push fallback**: if the tree is still dirty when the runner pushes (`git push` or `open_pr`), it commits the rest as `WIP: <session title>` and tells the agent to commit with a proper message first.
- **MCP — the egress proxy adds the bearer.** `eri-brain` and `eri-coding` are wired
  in `mcp-adapter.json` as `<egress>/mcp/<server>` with `Authorization: Bearer <session
  token>`. The token is minted with an `mcp` claim (full access only); the proxy
  (`egress.py`, `/mcp/{server}[/…]`) verifies it, **swaps it for the MCP bearer**
  (`CODE_MCP_TOKEN_FILE`, read by the proxy only) and relays streamable HTTP (POST/GET/
  DELETE, SSE streamed, `mcp-session-id` both ways; cookies and other headers dropped).
  Upstreams: `CODE_MCP_BRAIN_URL` / `CODE_MCP_CODING_URL` on the proxy; on the runner the
  same variables only switch the server on. `agentmemory`, `context7` and `codegraph` are
  local stdio servers (no credential).
- **Owner guard**: `CODE_FULL_ACCESS_OWNER` (default `owner`). The runner-side credentials
  are personal, so `create` of a full-access session for any other profile is refused (403).
- **Residual risks (accepted, ADR 0005 §9)**: (1) code in the sandbox can read the session
  egress token and call the MCP servers **directly through the proxy**, bypassing the
  per-tool policy (an MCP write without a tap; the private-read flag not set). The proxy
  does not inspect JSON-RPC. Bound: the MCP token's own server-side scope, the session
  token's expiry, owner-only sessions. (2) The exfiltration guard matches named tools and
  command families: a script file the agent wrote (`python3 x.py` doing HTTP) is not
  recognised as a network command. (3) The full-access network is a normal bridge: what it
  reaches on the LAN depends on the host's firewall, not on this repo (agentmemory is
  reached directly). (4) Before any private read, everything in the workspace (possibly a
  private repository) can leave through a tap-free `fetch_content` URL.
### 83.4 Engine 0.85.1 → 1.1.0, context files

The MCP extension and the open default toolset require Pi 1.1.0 in the sandbox image:
a pin bump in `code-sandbox/tools/package.json` (locked; also
`@colbymchenry/codegraph` for the local codegraph MCP server), an image rebuild, and a P0
eval rerun — never an in-place upgrade. The MCP servers are **version-pinned in the same
lockfile** (`@agentmemory/mcp`, `@upstash/context7-mcp`) and run from `node_modules` by
absolute path: a lazy MCP start must never `npx -y` an unpinned package inside the
session sandbox. The default regime additionally passes `--no-mcp`.
Skills need no new wiring: the person's ERI skills already flow per session
(SPEC §42.10, `write_skills` → `eri-skills/`, loaded on request).
Static context files (`AGENTS.md`, …) are copied from `CODE_PI_EXTRA_DIR` (flat, text,
readable) into the agent dir; they can never overwrite engine-owned files
(`models.json`, `settings.json`, `mcp-adapter.json`, `gitconfig`, `pip.conf`, `npmrc`).
`PI_OFFLINE=1` stays on; the full-access regime does not need it, but it costs nothing.

### 83.5 Selftest

`POST /selftest/egress` is parameterised by regime: the egress LLM check runs in both; the
public URL check is **blocked** in the default regime and **reachable** in full access
(`expect_blocked=not full_access`).

### 83.6 Deploy (owner, on the host)

1. Create the two scoped tokens (GitHub fine-grained; MCP bearer). The GitHub token goes
   to the **code-runner** secrets dir, the MCP bearer to the **code-egress** secrets dir
   (0600 each; neither container needs the other's).
2. Host compose (`.bak-<date>-<tag>` first): remove `internal: true` from the `code-sandbox`
   network; add to code-runner `CODE_FULL_ACCESS=1`, `CODE_MCP_BRAIN_URL`,
   `CODE_MCP_CODING_URL` (switches), `CODE_MCP_AGENTMEMORY_URL`, `CODE_GITHUB_TOKEN_FILE`,
   optionally `CODE_GITHUB_USER_NAME` / `CODE_GITHUB_USER_EMAIL` and `CODE_PI_EXTRA_DIR` (a
   host dir with the server `AGENTS.md`); add to code-egress `CODE_MCP_BRAIN_URL`,
   `CODE_MCP_CODING_URL`, `CODE_MCP_TOKEN_FILE` and attach it to the network where the MCP
   servers live.
3. Pull the new sandbox image (the Pi bump changes it), restart code-runner.
4. End-to-end check: a session on `second-brain` where `web_search` and `fetch_content`
   work without a tap, a brain MCP read works (through the proxy), then `fetch_content`
   asks with the "private data" reason, `git push` asks the phone and is performed by the
   runner, and `grep -r ghp_ /home/agent` inside the sandbox finds nothing (a `curl` asks in
   full access: `readonly.py` does not classify it as read-only).

### 83.7 Tests

`tests/test_policy.py`: the full matrix (deny/ask/allow, the MCP verb table with 34 read and
25 write tool names — including `codegraph_explore` and the hyphenated context7 tools,
credential reads, **any agent-dir reference in bash**, unknown-tool fail-closed, the
conditional scopes of installs and network tools) plus the adversarial cases of the
2026-10-17 Codex review (inline interpreter code, one-shot runners, git remote in any
form, MCP write-verb precedence and gateway fail-closed, read-tool path gating).
`tests/test_sandbox.py`: argv (git env present only in full access, no secret in env),
`--tools` arg, `config_files` (gitconfig with **no credential at all**, mcp-adapter, extra
files, no engine-file overwrite). `tests/test_sessions.py`: `_mcp_config` (remote servers
via the proxy with the session token, pinned local servers), `_extra_files`, `network_ok`
regimes, **owner guard**, and the review fixes: a full-access engine start with both
secrets configured leaves **neither in the agent dir nor in the docker argv**; research
(web search, fetch, context7, pytest) is tap-free; a Brain MCP read switches `fetch_content`
and `curl` to a phone tap with the reason on the card; an approved `git push` is performed
by the runner (chained push refused). `tests/test_policy.py`: `reads_private`, the
exfiltration guard, runner-side push decision, runner tools (`graph_*`, `host_*`) not
"unrecognised". `tests/test_api.py`: the proxy's `/mcp` route adds the bearer, drops the
session token and cookies, refuses missing/foreign tokens, tokens without the `mcp` claim
and unconfigured servers. Full suite: 752 passed.

