# ERI Code: a coding agent with you in control

ERI Code is a coding agent. You give it a project and a task. It reads, edits, runs tests and can open a pull request. It works in
a **sandbox**, and risky steps wait for **your tap** on the phone.

ERI Code is **experimental**. It is switched on by your administrator.

## Start a session

1. Open ERI Chat (web or Android) and choose **Code**.
2. Choose the **project**. The list shows local folders and repositories you connected (GitHub or Forgejo).
3. Choose **how to work** (see below).
4. The workspace is made ready. Nothing runs yet.
5. Write your first message. That message is the task.

You can also start from a chat ("code this") or from a ticket in a work space.

### How to work

| Choice | What it does |
|---|---|
| **Work on a branch** | A separate copy (a git worktree) on a new branch. Your folder is not touched until you keep the changes |
| **New project** | A new empty repository in the projects folder |
| **Directly in the folder** | Changes the folder itself. It needs your approval on the phone. A snapshot is taken first so you can undo |

A clone from GitHub or Forgejo works too: pick the repository and ERI clones it. Its credentials are removed from the clone.

## A session

- You see a timeline: what the agent reads, runs and decides.
- You can write more messages at any time. You can stop it. Stopping is not an error.
- The agent can look at your project's **code graph** and at earlier coding sessions for the same project.
- When you close a session, a summary goes to your coding journal, so the next session can pick up.

## Four modes

You can switch mode while the session runs. The change applies from the next step.

| Mode | In plain words |
|---|---|
| **Classic** | Asks for every risky action. Never asks for reads or local work |
| **Plan** | Read-only. It studies, then shows a **plan** for you to approve |
| **Semi-auto** | Asks only for the serious things (see below) |
| **Full-auto** | Asks almost nothing. Automatic snapshots, backups and an audit trail |

All four can do the same things. The only difference is **which actions wait for your tap**.

### Plan mode and execute

Plan is the safe way to start something big.

1. Choose **Plan**.
2. The agent can only read. Edits and commands are refused with the message "Plan mode: read-only until the owner approves the plan".
3. It writes a plan: a proposal, a design and a list of tasks.
4. You choose **Approve**, **Request changes** (say what to change) or **Reject**.
5. After approval it **executes** the tasks one by one. It checks its work at the end.
6. The option **Run the tasks one by one** skips the plan approval. It writes a short plan, runs the tasks in order, saves a commit
   after each task, and stops at the first failure.

Plan mode uses OpenSpec. If the project has no OpenSpec folder, ERI asks before it makes one.

### Semi-auto and Full-auto are opt-in

- Switching to **Semi-auto** from Classic or Plan asks you to confirm.
- **Full-auto** needs your **approval on the phone** for that session, and your administrator must allow it
  (`CODE_PERMISSION_BYPASS=1`; each person's right to it is a setting an administrator can change). It is never allowed on
  "Directly in the folder".
- Leaving Full-auto is free.

## Approvals on the phone

When the agent wants to do something that waits for you, you get an **approval card** on your phone and in the chat. The card says
what it wants to do. It never shows secret content. Tap **Approve** or **Refuse**. The session continues by itself.

### Change it in the web

**Settings > Me > Chat > Safety** (the page of ERI Code's safety settings) now ends with **Approvals of ERI Code**. Pick a preset,
**Quiet** (asks only for what is serious) or **Strict** (asks more often), then choose a mode and set each kind of action to
**Go ahead**, **Ask me** or **Never**. A cell you change is kept on top of the preset; **Back to the preset** clears them. The
kinds in the floor show as locked ("Always asks"), the server's own kinds are locked for anyone who is not an administrator, and
reads never ask in Semi-auto and Full-auto. The page shows the last five changes (a count, never a command). It needs your own
signed-in browser: a shared or automatic client gets a clear refusal and nothing changes. The per-category rate steps and the
per-person Full-auto switch are not on this screen yet.

### What always asks

This is the **floor**. It holds in every mode, for every person. There is one declared exception: an **administrator's own
Full-auto on the server's tools** (the `host_*` kinds below). Stopping ERI Code's own services is never lifted.

| Action | Why |
|---|---|
| A push to the main branch (the default branch) | it changes shared history |
| A force push | it can destroy work |
| A merge into the main branch | same |
| Deleting files outside the project worktree | cannot be undone |
| Destructive server commands, anything under `/boot`, stopping or restarting a service, writing to a database | can break the server |
| Reading a secrets file (`.env`, tokens) | secrets stay behind a tap |
| Sending data out after the agent read something private, to a host that is not known | stops a leak |
| Sending data out from the server (a `curl -X POST`, publishing a package) | same |

Stopping, restarting or deleting **ERI Code's own services** asks in Classic and Semi-auto. In Full-auto it is **refused**: the message says "propose it instead".

### What Classic also asks

Package installs, network commands, unknown tools, starting a child agent, writing through a connected tool (MCP write), pushes to
any other branch, and rewriting git history.

### What Semi-auto asks, besides the floor

Semi-auto asks little, but not nothing:

- a server command the checker cannot read or does not know (unclassified commands ask)
- on the server: `mv` or `cp` in a service folder, writes to files outside the worktree, and writes through a connected tool to your personal data
- for a person who is not an administrator: package installs, inline code (`python3 -c`), unknown tools and anything not on the
  list of plain forms (tests, linters, builds and local git in the worktree)

### What never asks

- Reading, searching and looking: `read`, `grep`, `ls`, `git log`, `git diff`, logs.
- Edits, tests, builds and local git in your own worktree.
- A web search or a page fetch.

### Safety nets that replace taps

- Before a history rewrite: a **snapshot** of the whole working tree.
- Before a force push: a backup of the remote branch.
- Before a config file change on the server: a `.bak` copy.
- Every automatic action is listed in the timeline, and a summary at the end lists the risky ones.

### Limits

- A burst of requests is slowed down per kind of action. If the limit stops a session, it says so. It never loops silently.
- After six failed steps in a row the session **pauses** and says so. Tap **Resume** after you looked.

### Tune it

Your approval rules are data. There are two presets: **Quiet** (default) and **Strict** (Semi-auto and Full-auto ask like Classic
for anything that is not a read or the session's own work). Today you choose one through the settings route
(`PUT /v1/app/settings/approvals`). There is no screen for it in the apps or the web yet. Only an administrator can
loosen the server-related rules, and the floor stays.

A secrets level (`redact`, `ask`, `read`) is only a proposal (ADR 0014). Today a secrets file asks.

## Projects and sandboxes

- Each session works in a **sandbox**: a container with your project in `/work`. It has no passwords or tokens inside.
- **Pushes and pull requests are made by ERI Code's runner**, not by the sandbox, with a narrow token.
- Your own project folder is not touched in **Work on a branch**.
- The sandbox cannot run `docker`, `sudo` or `ssh`, and cannot write outside `/work` and `/tmp`. This holds in every mode.
- In a **work space**, a session starts in Plan mode when it comes from a ticket, and full-access rules follow the space.
- **Server tools** (working on the server itself, the `server` project) are only for people your administrator allows.

How the sandbox reaches the internet: [ERI Code and the network](eri-code-network.md).
