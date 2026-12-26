# ADR 0005: ERI Code gets full access — network, GitHub and MCP — gated by phone approval

- Status: **accepted, implemented** (proposed 2026-10-17; review fixes 2026-10-18, §9): full-access sessions with the phone-approval wait in `code-runner/code_runner/api.py`
- Contract: SPEC §83 (the full-access regime), amends §25.3, §25.6, §25.9

## Context

ERI Code (Pi in `code-sandbox`) launched with a network-less sandbox: egress only
reaches the LLM proxy, there is no GitHub token and no MCP server. The result —
reported as a ticket — is that an agent asked to work on a public repo cannot even
`git push`, and one that is asked to investigate an online problem cannot read it.

Pi Web (the same Pi binary on the host) has the opposite property: full tools, full
network, MCP, memory — but it approves nothing. The owner wants ERI Code to be as
*capable* as Pi Web and strictly *safer* than it: a prompt-injected agent should get
capability, not autonomy. Anything that changes state or moves data out stays behind
a phone approval.

The two previous boundaries — no network, no credentials — are replaced by a single
boundary that can be reasoned about: the policy matrix in `code_runner/policy.py`,
applied by the runner to *every* tool call through the existing `gate.ts` hook.

## Decision

1. **The network boundary moves from isolation to the approval gate; the credential
   boundary stays.** The sandbox network loses `internal: true` and the session gains
   the MCP servers, but **no credential enters the sandbox** (§9): GitHub pushes run
   in the runner, the MCP bearer is added by the egress proxy. The runner refuses to start a session in
   the wrong regime (default regime demands an internal network, full access demands
   a non-internal one) — misconfiguration fails closed, in both directions.
2. **The risk matrix replaces the §25.6 table in full-access mode** (`CODE_FULL_ACCESS=1`):
   - *deny, even with approval*: docker/podman/nsenter/sudo/su/ssh, writes outside
     `/work`+`/tmp`, reads of agent-dir config files and any bash reference to the
     agent dir — an **extra layer only** (regex over a shell the agent controls is
     not a boundary; the dir holds no real credential, §9);
   - *ask, phone*: `git push` (performed by the runner, §9), other git remote operations, `gh`, destructive git, package installs,
     network-sending bash, MCP **write** tools, autonomous child agents (`pi-worker*`)
     and mesh messaging (`agent_send`/`agent_request`);
   - *allow*: reads and local git (including `git commit`), the built-in web read tools
     (`web_search`, `fetch_content`, …), MCP **read** tools (verb-segment match on the
     tool name), and provably read-only bash per `code_runner/readonly.py`
     (ADR 0004, extended from host tools to sandbox bash).
   - The default regime is untouched: its allowlist, its internal network and its
     egress-only world keep working, and an unknown tool in it still passes through
     the closed allowlist. In full access, an unknown tool is *ask* — the default
     toolset is open, so fail-closed is the only sane default.
3. **Credentials are scoped and stay outside the sandbox** (rewritten 2026-10-18, §9).
   The GitHub token is fine-grained (one repo, no account scope) and read by the runner
   only; the MCP token is separate from Pi Web's and read by the egress proxy only.
4. **MCP servers**: `eri-brain`, `eri-coding`, `agentmemory`, `context7`, and
   `codegraph` as a **local stdio server of the sandbox image** (the same
   `@colbymchenry/codegraph` package the host runs): the agent can index and explore the
   project it is working in, without host pre-indexing. The runner generates the
   per-session `mcp-adapter.json` in the agent dir (remote servers point at the egress
   proxy, with the session token); static context files (`AGENTS.md`, …)
   come from `CODE_PI_EXTRA_DIR` and can never overwrite engine-owned files.
5. **Engine upgrade 0.85.1 → 1.1.0 in the sandbox image** — required for the MCP
   extension and the open default toolset. Per the pinning rule this is an image
   rebuild + P0 eval rerun, never an in-place upgrade. The legacy regime additionally
   passes `--no-mcp` so a stray adapter file can never enable MCP there.
6. **Read-only auto-approval is preserved for every scope** (ADR 0004): a command the
   classifier proves read-only is auto-approved even when it is *external*. (Note:
   `readonly.py` does not know `curl`/`wget`, so in practice they always ask in full
   access.) Exception: once the session has read private data, the network family is
   never auto-approved (§9).
7. **Selftest** (`POST /selftest/egress`) is parameterised: the default regime expects
   the public URL to be *blocked*; full access expects it *reachable*, in both cases
   next to the egress LLM check.
8. **The gate inspects the exact command that will run.** `gate.ts` forwards bash
   commands **unclipped** (a clipped command could hide a payload beyond the cut;
   the runner-side policy now sees what Pi executes) and clips only other string
   args to 64 KiB with a visible marker. The policy closes the bypass classes the
   2026-10-17 Codex review found: inline interpreter code (`python3 -c`, `node -e`),
   one-shot runners (`npx`/`bunx`/`pnpm dlx`) and git remote ops **in any flag form**
   are ask; any bash reference to the agent dir (read, write, glob, `cd`) is deny;
   a write verb anywhere in an MCP tool name disqualifies it; an unknown or missing
   `mcp` gateway action is ask; `read` outside the workspace is ask in full access
   while `grep` of the agent dir is deny. (The `.git-creds` file introduced here was
   removed by §9: no GitHub credential in the sandbox at all.) The MCP servers
   `agentmemory` and `context7` are version-pinned and run from `node_modules` (never
   `npx -y`); and a full-access session of any profile other than
   `CODE_FULL_ACCESS_OWNER` is refused before anything is written.
9. **Review fixes (2026-10-18).** The review of old PR 301 found that the GitHub token and
   the MCP bearer were written as files into the agent dir and "protected" by regex
   rules on bash commands — not a boundary, since the agent controls the shell
   (`base64`, variables, a script file all dodge a pattern). Changes:
   - **GitHub**: no token, no credential helper, no `.git-creds` in the sandbox. A
     bash `git push` in full access is an *ask* the runner fulfils itself after the
     tap: it pushes `HEAD` of the session worktree to the session branch of the
     repository's own GitHub origin (the token only in the `GIT_CONFIG_*` env of that
     one runner-side git process, as for the end-of-session PR). A chained command is
     refused before the tap. The agent's command never runs; it receives the outcome.
   - **MCP**: `eri-brain` / `eri-coding` are reached through the egress proxy
     (`/mcp/<server>`), which verifies the session token (`mcp` claim, full access
     only) and swaps it for the bearer it alone holds. `mcp-adapter.json` carries the
     session token only.
   - **Private data + open internet**: a per-session flag, set by the first call
     that returns private data (brain / coding / agentmemory MCP, host tools). Until
     then research is tap-free; after it, `fetch_content`, `source_check` and the
     bash network family ask the phone (never auto-approved), and the card says why.
     Plain `web_search` stays free.
   - The `token`-in-file-name deny now applies to the agent dir only (it used to deny
     `read` of `src/token.ts` while allowing its write).

## Consequences

- An approved `curl <url>` can exfiltrate data. Accepted (and after a private read
  even a read-only-looking one asks, §9): the approval card shows
  the exact command — the owner sees the destination before tapping — and the tap is
  the audit. This is the same exposure Claude Code and Pi Web already carry on the
  read side; the write side is where the damage lives, and it stays gated.
- `web_search`/`fetch_content` on arbitrary public pages is a read-side injection
  surface, identical to Pi Web and Claude Code. The containment is the same gate the
  rest of the matrix uses: injected text can ask, but it cannot act without the
  owner's phone.
- No MCP or GitHub credential sits in the sandbox (§9). The session egress token
  does, and it is enough to call the MCP servers through the proxy (residual risk
  below).
- The phone becomes the rate limit on state changes. A prompt-injected agent with
  full access can read the whole brain and the whole internet, and it can make at
  most one gated change per tap — each visible in the timeline as an approval with
  the exact command or tool call.
- Deploy is a host-compose change (network flag + `CODE_FULL_ACCESS` + the new
  `CODE_MCP_*` / `CODE_GITHUB_TOKEN_FILE` / `CODE_PI_EXTRA_DIR` env), with the usual
  `.bak-<date>-<tag>` backup; flipping `CODE_FULL_ACCESS=0` on a non-internal network
  refuses to start (safe direction), flipping it on an internal network likewise.

## Residual risk (accepted)

- **The session token reaches the MCP servers directly.** Code in the sandbox can
  read its own session egress token and POST to `<egress>/mcp/<server>`, bypassing
  the per-tool policy (an MCP write without a tap, a private read that does not set
  the flag). The proxy holds the credential but does not inspect JSON-RPC. Bound: the
  MCP token's server-side scope, the session token's expiry (session wall time),
  owner-only sessions. Closing it needs a per-call grant from the runner to the proxy.
- **The exfiltration guard matches families, not intent.** After a private read a
  script the agent wrote (`python3 x.py` doing HTTP) is not a "network command", and
  before any private read the workspace (possibly a private repo) can leave through a
  tap-free `fetch_content` URL. Accepted; the guard closes the easy chain an injected
  page would try (read memories, then fetch a URL carrying them).
- **LAN reach.** The full-access network is a normal bridge: which LAN services the
  sandbox can reach (agentmemory is reached directly) is decided by the host firewall,
  not by this repo. The deploy step must keep private ranges closed except the
  services the session needs.
- **Script-based egress without a named tool.** An approved *or read-only*
  command can in theory smuggle data out through a protocol the matrix does not
  name (e.g. an installed binary speaking DNS/HTTP). Closing this completely needs
  an egress broker (all outbound through the runner, like the LLM egress already
  is). Accepted for now: the owner approves every external-scope command with the
  exact text, no credential is in the sandbox to steal, and the
  default regime is unchanged (internal network, so this surface does not exist
  there).
- **Read-side prompt injection** from public pages via `web_search`/
  `fetch_content`, and from the brain's own documents: identical exposure to Pi Web
  and Claude Code; the gate is the containment.
- **Policy regex is deny/ask-by-pattern, not a sandbox.** A novel bypass means an
  *ask*, not a deny (fail closed) — the cost of a novel bypass is one phone tap, not
  a silent action. That is the trade the whole ADR makes: the phone is the sandbox.
