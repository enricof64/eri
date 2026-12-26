## 1002. Issue triage: reproduce a public issue in a sandbox, answer it with a template (2026-12-26, branch `feat/issue-triage-*`)

**Status: design plus the slices listed in 1002.9; read the status of each slice there.** Decision record: `docs/adr/0016`. Builds on §68 (tracker
sync), §69 (outbound), SECURITY.md «Tracker sync». Examples are invented.

### 1002.1 Flow

```
forge issue / comment ──► sync engine (apply_issue) ──► ticket (external, quarantined)
                              │ same payload, in memory
                              ▼
                     triage.on_issue()  ── gate: not an import, issue open, not locked, not a PR, not ours,
                              │             author external (or already triaged), content hash changed
                              ▼
                  heuristic gate ── suspicious ──► internal note + counter, STOP (no run, no reply)
                              ▼
                  sandbox runner ── unavailable ──► internal note (+ need_info only if the text lacks basics)
                              ▼
                  structured result (schema 1002.3)
                              ▼
        POST /v1/internal/tickets/triage/{tid}/outcome  (service credential)
            ├─ internal comment by agent:eri (never in the outbox)
            ├─ labels triage:confirmed | triage:needs-info
            ├─ event kind=triage (hash, verdict, template id)  ← the limits are counted from these
            └─ public reply: ONE outbox row origin=triage, state pending (auto) | held (draft)
                              ▼
        send_row: re-render from template id + params, compare, filter again, narrow token, send
```

### 1002.2 Who may trigger and reply

Triage starts when the sync creates an external ticket, edits its title or body, or brings a new external comment on an open one (a label or assignee change starts nothing). Never in
`run_import`. Never for a pull request, a bot-authored issue, a locked or closed issue, a comment by a bot or by the credential's own login. A
thread where an account with a role on the repository (OWNER, MEMBER, COLLABORATOR) has commented keeps triage **internal**
(the maintainers are already talking). Modes: `TICKETS_TRIAGE=off|draft|auto` (default `draft`); a tracker's `meta.triage`
overrides it for that tracker. Hard limits (server side, from events): 3 replies per issue lifetime, at most one per verdict
change, 20 per hour and 100 per day globally, a cooldown of 10 minutes between two replies on the same issue.

### 1002.3 Structured result

```json
{"verdict": "reproduced|not_reproduced|need_info|not_a_bug|duplicate_candidate|unsafe",
 "summary": "one sentence, plain text, at most 300 characters",
 "questions": ["version", "steps", "expected_actual", "logs", "environment"],
 "log_excerpt": "internal only, at most 2000 characters"}
```

Anything else is dropped; a result that does not parse is `need_info` with no questions, which sends nothing. `questions` are ids from the
fixed list (at most 5); their text is the template's. `log_excerpt` is shown only in the internal comment.

### 1002.4 Public templates and the filter

Public replies exist for `reproduced` (thanks, reproduced, a fix will be worked on), for `need_info` / `not_reproduced` (thanks,
could not reproduce, please add: the listed questions) and for `precheck` (nothing was run because no sandbox is available: the
report lacks the basics; it says so and asks, and never claims an attempt). `not_a_bug`, `duplicate_candidate` and `unsafe` never produce a public reply (the owner
decides). Templates: English by default, it and fr when the reporter's text is detected as such. The signature names the replying assistant
(`speaker_name(person)`) and says it is an AI assistant of the maintainer. The summary passes the filter or the reply is not sent: plain text,
max 300; no markdown link or image, HTML, `@mention`, `#123` issue reference, backtick or code block; no URL except `github.com/<owner>/<repo>/...`
of the tracked repository and the hosts in `TICKETS_TRIAGE_DOCS_HOSTS`; nothing that looks like a key, token, email address, IP address or
absolute file path; no six-word run copied from text the sandbox read that is not in the issue itself. The same filter runs when the row is sent.

### 1002.5 Sandbox contract

**Reproduction is off by default (`TICKETS_TRIAGE_REPRO=off`) and requires a runner that declares the dedicated `isolated` profile; the ordinary ERI Code sandbox must not execute issue text (audit 26/12). Conditions of the profile: SECURITY.md «Reproduction is off».** What follows is the interface that profile implements.

The runner interface takes the repository (owner/name, default branch), the wrapped issue text and the command allowlist, and returns the
raw structured result plus the texts it read (for the n-gram check). Allowed commands: the repository's own `pytest`, `cargo test`, `npm test`,
`make <target>` where the target exists in the Makefile, and the reporter's steps only when each is a plain invocation of one of those. Anything
else in the issue is not run. Caps: 15 minutes wall time, the sandbox profile's CPU and memory limits. A tool that would need an approval makes the verdict
`need_info`; the owner's phone is never asked for triage. The sandbox has no token and must carry no Brain MCP token: an adapter must prove that before it is installed (a session mints an MCP token when remote MCP is configured, `session_run.py`; no per-session off switch was verified).

### 1002.6 Token

Reply token: GitHub App installation token for the single repository with `issues: write` (`metadata: read` is implied). The tracker must
use an `app:<installation>` connection; with another kind of connection the reply is not sent (`triage_needs_app`). The App needs the
`Issues: Read & write` permission, already part of the sync's permission set.

### 1002.7 Observability

Audit log lines carry counts and verdict codes only. The owner's digest gets one line of counts (triaged, replied, held, suspicious, skipped).

### 1002.8 Fix proposal

On `reproduced` the assistant may open a Plan-mode session in the sandbox workspace linked to the internal ticket. A PR or push stays behind the
owner's phone approval. The public line "a fix will be worked on" is part of the `reproduced` template and is only sent after a reproduction.

### 1002.9 Slices

1. This section and the ADR.
2. eri-brain-api: apply flags, triage routes (state, outcome), internal comments never enter the outbox, server-side limits.
3. brain-assist `tickets/triage/`: gate, schema, templates, filter, orchestration, `send_row` re-check, fake runner, tests.
4. Docs: SECURITY.md, configuration. NOT built: a real sandbox adapter, the fix-plan session, and the owner digest line (the counters exist in memory only).

Stored text: the internal note and the reply copy are written with `trust=external`. State is shown with the labels `triage:confirmed` / `triage:needs-info`. `meta.triage_person` (optional) names the person whose assistant name signs replies; empty = the instance name.
