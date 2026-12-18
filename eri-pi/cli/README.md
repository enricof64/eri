# eri

ERI Code in your terminal: QuERI, ERI's models, the approval policy of ERI
Code, the advisor, the activity line, your spend. The same rules as ERI Code in
the app, on your own machine (Mac, a server over ssh, Termux).
It runs on [Pi](https://github.com/earendil-works/pi) (MIT) as a dependency, not a fork: see
[Built on Pi](#built-on-pi) and `eri about`. Pi's name is deliberately not shown in `eri`'s own
screens (SPEC §481).

```bash
npm install -g https://<your-server>/app/eri/enricof64-eri-0.5.0.tgz   # Node ≥ 22.19 (also Termux)
npm install -g ./enricof64-eri-0.5.0.tgz                               # or from a downloaded file
eri login https://<your-server>                # «Accedi con Pocket ID»: open the URL, enter the code
eri                                            # interactive; eri -p "…" prints one answer
eri update                                     # the latest release of your ERI server
eri doctor                                     # server, token, models, advisor, spend, session mirror
eri about                                      # what eri is built on, and the licences
eri logout                                     # revokes the token on the server, then forgets it
```

`eri login` offers «Accedi con <provider>» first when the server has one (device
grant, SPEC §94.6); `--provider <id>` picks one, `--no-provider` goes straight to
pasting the «Collega l'app» QR text or code. `/login` inside a running session
offers the same ERI sign-in instead of the engine's own AI-model providers, even before
a first `eri login` (SPEC §140).

`eri --help` lists eri's own commands, then the options of the agent engine.
Contract: SPEC §93, §94.6, §480 (advisor and spend) and §481 (this file's
naming) of the ERI repository; design: ADR 0006.

Other commands (`eri <command> --help` prints each one's usage):

| Command | What it does |
|---|---|
| `eri model [status\|use\|add-endpoint\|rm-endpoint\|doctor]` | where the model comes from: the ERI server, a local model, or your own API key; works with the server off |
| `eri key set\|rm\|status PROVIDER` | your own API keys (OpenRouter, Anthropic, Google, Mistral, OpenAI) in the system keychain, never as an argument |
| `eri budget [show\|set]` | spending caps for your own API models (default $2 per conversation, $20 per month), the same file the desktop apps use |
| `eri sync status\|pause\|resume\|enable\|disable\|purge` | the read-only mirror of this terminal's sessions to ERI Code (`--here` for this folder) |
| `eri remote enable\|disable\|status\|log` | see and drive a session from ERI Chat and the web (off by default, typed confirmation) |
| `eri brain`, `eri ask`, `eri task`, `eri note`, `eri agenda` | the Brain from a shell (below) |
| `eri profile`, `eri docs`, `eri acp`, `eri completion`, `eri about` | described in the sections below |

**Where things live.** `~/.eri/agent` (sessions, settings, `eri.json`, the
token in a 0600 file, `advisor.json`); a project's own settings in `.eri/`.
Your own `~/.pi` or `PI_CODING_AGENT_DIR`, if you also use Pi, are never read
or touched.

## Your own rules (commit trailers, conventions)

eri carries no personal preference of its own. Yours go in two places, both yours:

- **`~/.eri/agent/AGENTS.md`**: instructions for every project, read at the start of each session (the
  project's own `AGENTS.md` / `CLAUDE.md` still apply on top). Put there how you want commits written, for
  example "end every commit message with `Reviewed-by: Your Name <you@example.com>`", your language, your
  conventions. The model can read this file, never the token files next to it.
- **`eri profile set-trailers "Key: value" ...`**: the same for commit trailers only, per profile, stored in
  `eri.json` and added to the prompt as one short instruction; `eri profile set-trailers` alone clears them,
  `eri profile trailers` shows them. Empty by default: nothing is added.

eri never invents a git identity: with no `user.name` / `user.email` configured it stops and asks.

**Custom commands.** A Markdown file in `.claude/commands/` of the project (Claude Code's format) or in
`~/.eri/agent/commands/` becomes a `/name` command; `$ARGUMENTS`, `$1`, `$2` work. Pi's own prompt templates
(`~/.eri/agent/prompts/`) keep working. Only the folder's direct `*.md` files are read (no sub-folder
namespaces, no `!`-shell lines).
## Use eri without a server

No ERI server, no VPN, no token: point eri at a model that runs on your machine or
network (llama.cpp's `llama-server`, Ollama, LM Studio, vLLM, any OpenAI-compatible endpoint).

```bash
eri login --local                                         # llama-server on http://127.0.0.1:8080/v1, first model it lists
eri login --local --base-url http://127.0.0.1:11434/v1 --model qwen2.5-coder:7b   # Ollama
eri                                                       # interactive
eri -p "explain this repository" </dev/null               # one answer; no --provider/--model needed
```

`eri login --local` checks the endpoint (`GET /models`; `--no-verify --model ID` skips it), adds a provider
called `local` to the agent engine's `models.json` in `~/.eri/agent` (your other entries stay) and remembers
the choice in `eri.json`. The ERI server's models, the advisor, the Brain, the spend line and the session
mirror are off: this is the plain terminal agent with ERI's approval policy. An ERI login, when you have
one, wins over the local model; `--provider` / `--model` still pick anything per run. `eri doctor`
shows the local model. Without any configuration, `eri -p` still exits 4 and says to run `eri login`.

`eri -p "prompt"` with a pipe on stdin that stays open and sends nothing no longer hangs: after 3 s
without a byte it continues without stdin (and says so); `cmd | eri -p "explain"` still reads the data.

## After 0.3.0: linked to the Brain, for work

`eri` stays a work tool and is **linked** to your ERI Brain when it has the network and a login (SPEC §482); offline it starts exactly as before, with a
`brain ○ offline` segment and no error. What it gets by default is **work context**: a short recall of the earlier sessions of the project you are in
(and the ticket, with `eri --ticket ERI-42`, which also labels the mirrored session). Personal data (memories, tasks, notes, agenda, saving a fact) is **off**:

```bash
eri brain personal on --yes     # this login only; ignored with -p, in pipes and with ERI_TOKEN (CI); ERI_BRAIN_PERSONAL=0 forces it off
eri brain personal off
```

Saving a fact (`remember`) asks every time.

From a shell, without the TUI (SPEC §483; the same routes as the apps, **work space by default**):

```bash
git diff | eri ask "review this diff"          # answer on stdout; --json for scripts
eri task add "call the notary" --due 2026-12-01  # task list [--when today|overdue|week], task done REF
eri note add "decision: use pnpm"               # note search WORDS
eri agenda week
eri task list --personal                        # the personal space instead (asks once; --yes in scripts)
```

`--space ID` (or `ERI_SPACE`, or `space` in `eri.json`) picks the work space when there are several. Exit codes: 0 ok, 1 usage,
2 nothing found, 3 server, 4 not logged in, 5 the answer needs a confirmation in the app. No colour is printed. The server needs `CODE_CLI_BRAIN=1` (and `CODE_CLI_BRAIN_WRITE=1` for `remember`).

**Profiles** (SPEC §484): a personal and a work server, or two people on one machine.

```bash
eri profile add work --server https://assist.work.example --space ws_…
eri login --profile work          # signs in to it; its token is kept apart, in the same 0600 file
eri --profile work                # or ERI_PROFILE=work; eri profile use work makes it the default
eri profile list                  # * marks the active one
```

A profile is one server, one login and one space; its sessions live in their own folder, so `--resume` never crosses spaces.

**Completion** (SPEC §485), for eri's own commands and flags only (not the engine's):

```bash
source <(eri completion bash)      # or zsh; fish: eri completion fish | source
```

## After 0.3.1: tickets, work context and project memory

With a work space (`eri --space ws_…`, `ERI_SPACE`, or `space` in the profile; SPEC §497) the session also gets the **work context** of that space and a
few ticket tools. Without one nothing changes and nothing extra is asked of the server.

- At the start: the ticket you named with `--ticket ACME-12` (fields, last comments) or, without one, your few open tickets, added to the prompt as data.
- Tools the model can use: `get_work_context` (projects, your open tickets, the project's latest decisions), `list_tickets`, `get_ticket` (reads), and
  `claim_ticket`, `transition_ticket`, `comment_ticket` (writes: **eri asks you every time**, and the space's policy may ask again on your phone; closing
  a ticket usually waits for you there, or becomes «proposed done»).
- **The server decides who you are in that space**: it checks you are a member, applies your role and projects, and the space's agent policy. A space
  you are not in looks like one that does not exist. eri never holds a key to a space, only your own login.
- Offline, with an older server or without the right: no tools, no message, no delay.

**`remember`, ready to use (SPEC §498).** Two explicit writes, both off until the *server* allows writes (`CODE_CLI_BRAIN_WRITE=1`, set by the owner;
the model sees the write tools only when they are on). eri asks you for every call, with the text, and the server refuses text that
still looks like a secret:

- `remember_project`: one fact about a **project** (a decision, a convention, a gotcha), filed under that project's slug and tagged with it, as
  your own memory, marked «to review» in the Brain. It works for work only: no personal switch needed, never the family's, never another person's.
  The next session in that project recalls it.
- `remember`: a fact about **you**. Only with `eri brain personal on --yes`, as above.

At most 10 saved facts every 10 minutes. Nothing is saved on its own: no hook, no end-of-session summary.

**Remote control** (SPEC §580, §771): mirrored sessions can be watched from the apps (SPEC §495), and a session can be seen and driven from ERI Chat and
the web once `eri remote enable` has been typed on that machine (off by default, refused with `-p`, in a pipe or with `ERI_TOKEN`). The server must allow it
(`CODE_CLI_REMOTE=1` and `CODE_CLI_SYNC=1`); a remote turn follows the session's permission mode and approval requests expire after 45 s.
Design notes: `docs/design/2026-11-25-eri-cli-remote-control.md`.

## Checklist and questions (SPEC §662)

The model has two more tools, only in the `eri` terminal (not in `-p` children of sub-agents): `todo` keeps its own checklist for
multi-step work (shown under the editor, restored by `/resume`, `/todos` prints it), and `ask_user_question` puts one question with
2-5 options (plus «Other», typed by you) instead of guessing. Without a terminal (`-p`, JSON, a web turn) the question never
blocks: the model is told to ask in its reply and stop.

## Sub-agents

The model can delegate with the `task` tool: a child `eri` in its own process and context (nothing saved), only its final
answer comes back; several at once run in parallel. Built-in agents: `scout`, `planner`, `reviewer` (read-only) and `worker`.
Add your own as `~/.eri/agent/agents/NAME.md` (frontmatter `name`, `description`, `tools`, optional `model`, `readonly: true`).
A child never has more permissions than your session has right now, and cannot ask you for a yes. A repository's
`.eri/agents` is ignored unless you list the folder in `~/.eri/agent/subagents.json` as `{"trustedProjects": ["/path"]}`.

## Signed approvals from the phone (SPEC §677, experimental)

The CLI side of approving a remote command with a key-signed approval from the phone exists (`eri remote pair|unpair`), behind `ERI_REMOTE_APPROVALS=1`
and a pinned key. Not described here as working end to end: without a pinned key a remote turn asks for approval the normal way (SPEC §771).

## Windows

Not yet run on a real Windows machine: the paths, the process handling and the permission rules are tested from Linux (SPEC §672). Use it there
to try it, and tell us what breaks. Git Bash (or Git for Windows) is needed, as for Pi.

## In your editor (SPEC §675)

`eri acp` is eri as an agent for editors that speak the Agent Client Protocol (Zed, JetBrains IDEs, Neovim, VS Code through an ACP client).
Log in once with `eri login`, then add `eri acp` as a custom agent (command `eri`, argument `acp`; optionally `--access plan`). The editor shows
the answer, the tool calls and its own approval dialog for every command eri needs a yes for. Not tried yet in a real editor.

## Models by role (SPEC §670)

`eri profile set-role plan|execute|review MODEL` (and `eri profile roles`) lets the profile use one model to plan (while in Plan mode: it
switches on entering and gives the other back on leaving), one to work (the starting model) and one to review (the `reviewer` agent and
`/review`). Nothing is set by default; a role you leave out changes nothing; a model you pick by hand with `/model` is never taken back.

With `worktree: true` (SPEC §669) each agent that changes files works in its own git worktree and branch (`eri/<agent>-<id>` under
`~/.eri/worktrees`, from HEAD, without your uncommitted changes), so parallel agents don't collide. What they left is committed on the
branch with your own git identity and trailers (never an invented identity); you review and `git merge` it, and `git worktree remove` the folder.

## Update notice

At the start of a terminal session eri tells you, in one line, when a newer version is published (same `latest.json` as `eri update`; checked at most once a day, 2 s timeout, never blocks, never prints in `-p`/pipes/CI/child agents or with `--offline`). Switch it off with `ERI_NO_UPDATE_CHECK=1`.

Without an ERI server (a raw endpoint, `eri login --local`) there is no address built in: set `updateUrl` (an https `latest.json`) in the profile's `eri.json`, or `ERI_UPDATE_URL`. A base URL of the form `…/v1/code/llm/v1` gives its server's address by itself.

## Checkpoints and /undo (SPEC §663)

In a git folder `eri` snapshots your files before each message (a private ref under `refs/eri/checkpoints`, your index, branch and stash
are not touched; ignored and >5 MB untracked files are left out). `/checkpoints` lists them, `/undo [N]` shows the diff and puts the
files back as before the N-th last turn, asking first; `/undo` again undoes the undo. `ERI_NO_CHECKPOINTS=1` turns it off.

## Commands in the background (SPEC §668)

The model can start a dev server, a watcher or a long build with `bash_bg` and go on; `bash_output` reads what it printed since the last
read (`wait_s` or `until "ready|error"` waits for it), `bash_stop` ends it. It needs exactly the permissions `bash` needs. `/jobs` lists the
running ones (`/jobs kill ID`, `/jobs out ID`); they all end when the session does.

## Hooks

Shell commands of yours that run on events, like Claude Code's: `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `SessionStart`, `SessionEnd`, `Stop`, `SubagentStop`, `PreCompact`. They live in `~/.eri/agent/hooks.json` (eri's policy refuses any model write into that directory) and, **only for a folder you have explicitly trusted**, in `<folder>/.eri/hooks.json` (same format, without `projects`):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "bash", "if": "git push", "hooks": [{ "command": "echo 'ask me first' >&2; exit 2" }] }
    ],
    "SessionStart": [{ "hooks": [{ "command": "git status --short | head -20" }] }],
    "Stop": [{ "hooks": [{ "command": "node ~/.eri/agent/hooks/stop-verify-tests.mjs", "timeout": 120 }] }]
  },
  "projects": { "/home/me/work/app": { "hooks": { "PostToolUse": [{ "matcher": "write|edit", "hooks": [{ "command": "npx prettier --write ." }] }] } } }
}
```

The hook gets JSON on stdin (`event`, `tool`, `input`, `cwd`, `session`, `prompt`; `Stop` also `stop_hook_active`, `PreCompact` `trigger`, `SubagentStop` `agent`/`task`/`output`). A hook blocks with exit 2 (stderr is the reason) or `{"decision":"block","reason":"…"}`; it can only tighten, never grant: the approvals still follow.

| Event | Exit 2 / block means |
|---|---|
| `PreToolUse` | the call does not run; the reason goes to the model |
| `PostToolUse` | the reason is appended to the tool result the model reads |
| `UserPromptSubmit` | the prompt is dropped (you see why) |
| `Stop` | the agent keeps working with the reason as feedback; after 6 consecutive blocks eri lets the turn end |
| `SubagentStop` | the reason is appended to the child's answer the parent reads |
| `PreCompact` | the compaction is cancelled (never when it recovers from a context overflow) |

`SessionStart`, `UserPromptSubmit` and `PostToolUse` can add context: print `{"additionalContext": "…"}` (or, for the first two, plain text). Default timeout 10 s (`"timeout"`, max 120); a broken or slow hook is ignored unless `"failClosed": true`.

**Folder trust, pinned to the content.** A repo's `.eri/hooks.json` never runs until you run `/hooks trust` in that folder. The approval stores the SHA-256 of the file and of every file inside the folder that a hook command names (e.g. `sh scripts/check.sh`). If any of them changes (a `git pull`, a fork updated by someone else), the hooks stop running and eri says "Hooks changed: review with /hooks diff and approve again with /hooks trust"; `/hooks trust` stores the new hash. This trust is separate from the one for `.eri/agents` (`trustedProjects`): a folder trusted for agents does not run its hooks. `/hooks untrust` revokes; the trust covers subfolders; a missing file means nothing runs. The model cannot write `.eri/hooks.json`, and the trust record lives in the protected agent directory (`hook-trust.json`). Limits: scripts outside the folder and anything a script downloads are not covered; the script is hashed when the session loads the hooks, not at each run. `ERI_NO_REPO_HOOKS=1` turns repo hooks off altogether.

`/hooks` lists them, `/hooks reload` rereads the files, `/hooks diff` shows what changed since you approved. A ready Stop hook, `core/templates/hooks/stop-verify-tests.mjs` (shipped as `templates/hooks/` in the package), runs the project's tests when the tree has changes and keeps the agent working while they fail (`ERI_VERIFY_CMD` points it at a fast subset: the hook timeout caps at 120 s).

## Plan mode with an approval (SPEC §616)

`/plan` (or Shift+Tab, `--access plan`) puts the session in read-only Plan mode: the model investigates and ends with a plan.
You get «Yes, carry out the plan», «Yes (Auto)» or «No, stay in Plan and revise» (type what to change). Yes leaves Plan mode and the
same turn carries the plan out. Without a terminal (`-p`) the mode never changes by itself.
## Saved permissions (SPEC §630)

At an approval prompt, «Yes, always in this project: Bash(npm test:*)» saves a rule in `~/.eri/agent/permissions.json`
(0600, kept per project, never inside the repository). `/permissions` lists the rules, `/permissions allow|deny "Bash(make build:*)" [--user]`
adds one, `/permissions rm RULE` takes it away. Rules: `Bash(prefix:*)`, `Bash(exact command)`, `Read(/dir/**)`, `Edit(/dir/**)`, `mcp(tool)`.
A saved yes never covers a command with `;`, `&&`, `|`, `$(…)` or a redirection, never lifts the dangerous-command list or the
guard after private data, and does nothing for a turn started from the web. A repository may add a `deny` list in
`.eri/permissions.json`; its `allow` is ignored (the agent could write it).

## Offline docs pack (SPEC 781.6)

`eri docs sync [--pack lite|full] [--url URL] [--prune]` downloads a pack of technical documentation (Stack Overflow good answers,
DevDocs, MDN, man pages, PEPs, tldr, the docs of our tools) into `~/.eri/docs` (`ERI_DOCS_DIR`) from your docs server
(`ERI_DOCS_URL`, token in `ERI_DOCS_TOKEN`). It is resumable, checks every file against the server's sha256, and does nothing when the
pack is current. `eri docs status` shows what is on this machine. `lite` is about 3-4 GB, `full` about 13 GB.

When the folder holds a pack, a session gets `docs_search` and `docs_open`: the same tools as ERI Code, with the same budget per turn
(4 searches, 3 opens), the same `copy:` flag on every result and a `Sources:` footer added to the final answer by eri itself, from the
tool log. They work with no server and no network. Keyword search always works; vector search also needs a local embedding server
(`ERI_DOCS_EMBED_URL`, model `bge-m3` by default: `llama-server --embedding -m bge-m3-Q8_0.gguf`), and the header of a result says
`mode: keyword` when it is off. A shard built on this machine and marked local-only (for example documentation you may not
redistribute) is never replaced, removed or uploaded by `sync`. Needs Node 22.19+ with the built-in `node:sqlite` (FTS5 verified on Node 24).

## Built on Pi

eri is built on [Pi](https://github.com/earendil-works/pi) (MIT, © 2025 Mario
Zechner, Earendil Works), the coding agent it runs as a dependency, not a fork.
Its licence text ships in this package (`eri about --license`), and so does the
one of pi-advisor (MIT, RimuruW), the advisor tool. `THIRD_PARTY_NOTICES.md` of
the ERI repository lists everything else.

## 0.5.0

- **Commands in the background** (SPEC §668): `bash_bg`, `bash_output` (wait for a line), `bash_stop`, `/jobs`.
- **Sub-agents in their own git worktree** (SPEC §669): `task` with `worktree: true`, one branch per agent.
- **Models by role** (SPEC §670): `eri profile set-role plan|execute|review`, `/roles`, `/review`.
- **In your editor** (SPEC §675): `eri acp`, for editors that speak the Agent Client Protocol (Zed, JetBrains, Neovim, VS Code via an ACP client).
- **Windows** (SPEC §672): fixes for paths, process handling and sign-in; still not run on a real Windows machine.
- **Remote control, phase 2, CLI side** (SPEC §677): approving a remote command with a key-signed approval from the phone. Off: it needs
  `ERI_REMOTE_APPROVALS=1` and a pinned key (`eri remote pair`).

## 0.4.0

Closes the gaps of the audit against Claude Code (SPEC §614-§625):
saved permissions («Yes, always», `/permissions`), plan mode with an approval (`exit_plan`, `/plan`) and a read-only shell
classifier, sub-agents (the `task` tool), hooks, `todo` and `ask_user_question`, a loop guard, Windows paths in the permission
layer, use without an ERI server (`eri login --local`), `.claude/commands`, your own commit rules (`~/.eri/agent/AGENTS.md`,
`commitTrailers`), and a one-line notice when a newer eri is published.

## 0.3.2

- **Tickets and the work context.** With `--space ID` (or `ERI_SPACE`, or `space` in the profile) the session can read the
  work context and the tickets of that space; `--ticket ID` loads the ticket into the start recall (SPEC 497). The server
  checks that you belong to the space. Claiming, moving and commenting on a ticket always ask first, and only exist once the
  server has `CODE_CLI_BRAIN_WRITE=1`.
- **Remember a project fact** (SPEC 498): an explicit, confirmed note filed under the project; never a secret.
- **`eri <command> --help`** now prints that command's usage (it used to answer «Unknown option»).
- **Not yet.** Driving a session from the phone (design only: `docs/design/2026-11-25-eri-cli-remote-control.md`).

## 0.3.1

- **The Brain, for work.** Linked to your server's Second Brain when it is reachable (SPEC 482): a short
  recall of the project at the start of a session, and nothing at all when offline (`brain ○ offline`).
  Personal data (health, finance, diary, private messages) is off unless you switch it on per profile.
- **From a shell.** `eri ask`, `eri task add|list|done`, `eri note add|search`, `eri agenda` (SPEC 483),
  `eri profile add|use|list|rm` and `--profile` (SPEC 484), `eri completion bash|zsh|fish` (SPEC 485).
- **Not yet.** Tickets and the work context, `remember`, and driving a session from the phone.

## 0.3.0

- **Advisor.** The executor can ask a stronger model of yours (an API key under ERI > Models) for a second
  opinion: `/advisor on`. Nothing is consulted before you say yes, once, with the cost and the fact that the
  context leaves your computer in the question; the offer made when the model keeps failing is that same
  question, never a second one.
- **Spend.** The status line shows your server's own figures (today, month against the cap); Pi's own `$`
  total is no longer drawn, so there is one number and it is the ledger's.
- **Without Pi's name.** `eri` is its own thing on screen and on disk (`~/.eri`); your `~/.pi` is never read.
  The credit and licences stay in `eri about`.
- **QuERI on mirrored sessions.** Sessions that sync to ERI Code are marked as terminal sessions.
- **Not yet.** The Brain (memories, documents, journal) is not in the CLI: use the app or ERI Code.

## Troubleshooting

- **macOS: `EHOSTUNREACH` to a server on your LAN.** macOS «Local Network»
  privacy is blocking `node`, even when the permission looks granted. In
  *System Settings → Privacy & Security → Local Network*, turn your terminal
  app off and on again, then quit the terminal with Cmd+Q and reopen it.

## Headless output, web, advisor hints, Claude Code files

- `eri -p "…" --output-format json` prints ONE result object (`type`, `subtype`, `is_error`, `result`, `num_turns`, `duration_ms`, `usage`); `stream-json` prints Pi's events one per line; `text` is the default. Only with `-p` (or non-interactive stdin/stdout).
- `/cost` shows what this session spent (a paid API model's price, tokens, how many paid advisor consultations); a local model costs nothing, a server model's spend is in `/doctor`.
- The paid advisor is OFF until you run `/advisor on`. eri may SUGGEST it (the same error twice, a repeated call, a long plan, a force-push or merge) in one line, at most three times a session, and never calls it by itself. `/hints off` or `ERI_NO_ADVISOR_HINTS=1` silences the suggestions.
- `fetch_content` reads a public web page as text (private addresses are refused, also through redirects). `web_search` exists when `ERI_SEARCH_URL` points to a SearXNG. `ERI_NO_WEB=1` removes both.
- For a folder you trusted (`/hooks trust` is for hooks; `.eri/agents` use `trustedProjects` in `~/.eri/agent/subagents.json`), Claude Code's `.claude/skills` and `.claude/agents` are loaded too; `.mcp.json` is not.

## Background sub-agents (off by default)

`task` can start a child and return at once (`background: true`), but only after YOU turn it on: `/subagents on` for this session, `/subagents default on [N]` to keep it (`~/.eri/agent/subagents.json`), or `ERI_SUBAGENTS_BACKGROUND=1`. At most 2 run at once (`/subagents max N`, up to 8), 20 per session, each is stopped after 30 minutes (`ERI_SUBAGENT_MAX_MIN`), and ending the session stops them all. The agent reads a result with `task_result` (it never waits for one), you list them with `/agents` and stop one with `/agents kill ID`. `task {resume: ID, task: "…"}` starts a new child that is told what the finished one was asked and answered. `/security-review` asks for a read-only security pass over your changes (`/review` is the general one).
## /loop and /schedule

`/loop 10m check the CI of my PR` sends that request again every 10 minutes (from 1 minute to 24 hours); `/loop` lists the active ones and `/loop stop [ID|all]` stops them. `/schedule in 30m …` runs once, `/schedule daily 09:00 …` runs every day at that time while the session is open. Only you can start one (the agent has no tool for it); at most 3 at once; a repeating one stops after 24 runs (`ERI_LOOP_MAX_RUNS`); a run is skipped while the agent is busy; nothing runs in Bypass mode; they all end with the session and nothing is re-armed at the next start.
## Shared project permission rules (off by default)

A repository can share `allow` rules in `.eri/permissions.json` (`{"allow": ["Bash(npm install:*)", "Edit(src/**)"]}`) so a team stops answering the same question. They do nothing until you open three locks: turn the flag on (`"projectRules": true` in `~/.eri/agent/permissions.json`, or `ERI_PROJECT_PERMISSIONS=1`), run `/rules trust` in the project and say yes to the list it shows (the approval is pinned to the file's SHA-256: if the file changes, the rules stop until `/rules diff` and a new `/rules trust`), and the rules must pass vetting (no shells, interpreters, `curl`, `docker`, `rm`…; Read/Edit only inside the project, never `.env`, keys or `.git`/`.eri`/`.github`). A shared rule only turns a question into a yes: it never overrides the deny list, a dangerous command or the exfiltration guard. `/rules untrust` revokes; `/permissions` shows what is active. Trusting a folder for agents or hooks does not trust its rules.
