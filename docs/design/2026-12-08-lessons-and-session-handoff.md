# Lessons from sessions, and resuming a session in another CLI

- Status: **proposal** (2026-12-08). Part A is shipped by the PR that adds this file. B2 is shipped in part (2026-12-09): the server route and `eri-capture resume`, SPEC §810.11; starting an ERI Code session from a pack, the «Riprendi in…» button and an audit table remain. B1 and the Code half of part A are proposals.
- Scope: SPEC §159 (procedural memory), §25.14 (Code memory), §810 (native capture), `integrations/eri-capture/`.
- Method: code read on `main` plus production counters (no content). Comparison with Beacon (MIT, `Asymptote-Labs/agent-beacon`): its memory loop (distill, review, promote, recall) and `handoff`. Beacon's cloud, evaluator and telemetry are out of scope.

## Riepilogo in italiano

ERI ha già un sistema di apprendimento delle procedure (§159): dopo una conversazione, un modello in background decide se salvare o correggere una procedura; è annullabile, ha tetto giornaliero, filtro segreti e dedup. In produzione ha scritto 3 procedure. Manca il pezzo per il codice: le sessioni di Code non diventano procedure, e la cattura nativa (§810) è accesa ma vuota (0 sessioni catturate). Questo PR rafforza le regole prese da Beacon (trigger obbligatorio, evidenza, niente dati privati in uno spazio di lavoro). Il resto (lezioni dal codice → proposte approvate dalla persona, e «Riprendi in…» tra CLI) è qui sotto come proposta.

## 1. What exists (verified)

| Piece | Where | State in production (2026-12-08) |
|---|---|---|
| Procedures ERI writes (`save_skill`, end-of-conversation review, «Non va») | `brain-assist/assist/skills/learn.py` | **Live**: 3 learned procedures (`reason=task`), 3 versions by ERI, 4 skills owned by the person |
| Gate: no secrets, `SKILLS_LEARN_DAILY_MAX`, ERI edits only its own, dedup by name/description, versions + undo, stale/«Non va» flags | `learn.save`, `skills/__init__.py` | Live |
| Code memory before a session: last sessions, project doc, code graph, lessons | `assist/code/memory.py` | Live; the lessons source is empty (below) |
| Native capture for any CLI: events in, one summary + lessons out, context back | `mem0-api/mem0api/capture.py`, `integrations/eri-capture/` (hooks for Claude Code, Codex, Pi; `ingest` for others) | Tables exist, `CODE_CLI_CAPTURE=1`, but **`capture_sessions` = 0, `capture_events` = 0, `coding_lesson` = 0**. The 143 Claude Code sessions in the journal come from the older SessionEnd hook, which writes a summary and no lessons |

So «lessons learned» exists for **chat** procedures, not yet for **code** sessions.

## 2. What Beacon does better (kept) and what is dropped

Kept (Part A, shipped here):

1. **The trigger decides loading.** Beacon refuses a vague description. `learn.save` now refuses a description that does not start with «Use when …» (`skills.learn_trigger`); the review prompt asks for a concrete trigger (request, command, error text).
2. **Grounding.** Beacon drafts a lesson from the source trace. The review now returns an `evidence` sentence (which steps or correction justify it); it is stored in `learned_ctx` and shown in the skill's `learned` view next to the conversation id.
3. **Promote only what earns it.** The prompt now says: prefer workflows, conventions and recurring failure causes; leave one-off gotchas out; do not copy what CLAUDE.md, AGENTS.md or the README already say.
4. **Nothing private in something shared.** A procedure learned in a work space (read by the whole space) is refused if it holds an e-mail address, LAN address, phone number or private host name (`skills.learn_private`). Personal procedures are unchanged.

Dropped: Beacon Cloud, the evaluator/scoring service, forwarding, sharing traces on beacon.sh, feedback command, dashboards («lenses»).

Not copied on purpose: Beacon asks approval before every write. ERI saves chat procedures at once because they are undoable and counted (decision of §159). For **code** the stakes differ (a skill reaches every CLI and teammate), so Part B1 uses approval.

## 3. B1 — Lessons from code sessions → project skills, with approval (proposal)

Flow, all on the existing stores:

1. **Capture on.** Mint one `code.capture` token per machine and install the hooks (`eri-capture install`). Without it there are no lessons to learn from.
2. **Candidates.** A weekly job (cron of the host, like the other jobs) reads `coding_lesson` rows of a project (the summariser already writes them, fenced as untrusted, deduped by `lesson_key`) and the session summaries. A background model (`SKILLS_LEARN_MODEL`) groups lessons that recur across at least 2 sessions and drafts ONE procedure per group with `evidence` = session ids. Reuse `learn.REVIEW`'s rules; nothing is saved yet.
3. **Review by the person.** Candidates appear in Studio → Skill → «Proposte» (shared component for Chat and Code): text, evidence (links to the sessions), scope «this project». Approve, edit, or reject (a rejection is remembered so it is not proposed again).
4. **Promotion.** Approve calls `learn.save(..., why="import")`-style path with the person's reviewed text: skill limits instead of the learned limits, `owner` = the person, `scope` = the project, `target` = `code` (+ `queri`). Same secret / private-detail / dedup checks, same versions and undo.
5. **Recall.** Code already injects lessons and journal before a session (§25.14). Add the project's approved skills to the Code prompt index; no new endpoint.

Guards: no write without approval; at most `SKILLS_LEARN_DAILY_MAX` proposals a day; a lesson is data, never an instruction (it stays fenced until a person approves it); sessions under `.eri/no-capture` do not exist in the store.

Effort: backend ~1 day (job, `skill_candidates` table, approve/reject routes), shared UI ~1 day, tests included.

## 4. B2 — Resume a session in another CLI (proposal)

Goal: a session started in Claude Code can be continued in Codex, QuERI or ERI Code, and the other way round, without copying a transcript by hand.

**Source of truth.** The capture store already holds, for every CLI that reports (Claude Code, Codex, Pi, QuERI, ERI Code): `capture_sessions` (user, project, client, status), `capture_events` (30 days: prompts, assistant text, tool names, in-project paths; tool output is never recorded; secrets are redacted on the device and again on the server) and, at the end, one summary coding session in the journal (`/v1/sessions/`, `source_ui` = the client). No new store.

**Resume pack** (`GET /v1/capture/resume?session_id=…`, capability `code.capture`, owner only, `_project_visible` as in `/context`):

```json
{"format": "eri.resume.v1", "session_id": "…", "client": "claude-code", "project": "eri",
 "goal": "first prompt, ≤ 600 chars", "summary": "≤ 2000", "decisions": [], "next_steps": [],
 "files_changed": [], "last_turns": [{"role": "user|assistant", "text": "≤ 600"}],
 "repo": {"branch": "…", "head": "…"}, "complete": true}
```

Rules: size cap 12 000 characters; the whole text is **fenced as untrusted** (like `/context`): the destination CLI receives it as background, «the files in the working tree are the truth»; no tool output, no environment, no tokens; when only the older hook ran, `complete=false` and the pack is the summary alone (degraded but useful).

**Destinations** (client side, `eri-capture resume <session> --to claude|codex|pi|queri|code`):

- Claude Code / Codex / Pi: starts the CLI with the pack as the first prompt (written to a 0600 temp file and passed as a file reference, never on the command line). It does **not** replay old approvals: the destination asks for its own.
- QuERI: same, through its first-prompt option.
- ERI Code (server sandbox): the Code API starts a new session in the project with the pack as the first message, under the person's normal Code access and approval policy.
- Headless host: print a detached `tmux` command instead of opening a terminal (Beacon does the same).

**Where the button is.** In the Code session list and session view (shared Chat/Code component), «Riprendi in…» with the destinations above. ERI Code is launched directly; for local CLIs the button shows and copies the one-line `eri-capture resume …` command, because a web page must not start programs on a laptop.

**Safety limits.** Same person only; project visibility checked; rate limit like `/events`; every resume is an audit row (session, destination, time); the pack never raises permissions (a destination starts as any new session); the pack is rebuilt on the server, never accepted from a client.

Effort: server route + format ~½ day; `eri-capture resume` for the 3 CLIs ~1 day; Code API start-from-pack and the button ~1 day.

## 5. Order I would do it in

1. Turn capture on for the server-side Claude Code and the Mac (needed by both B1 and B2; zero code).
2. B2 server route and the `eri-capture resume` command (small, useful at once).
3. B1 candidates and the «Proposte» view.

## 6. Shipped by this PR (Part A)

`learn.py`: `has_trigger`, `looks_private`, the `evidence` field and the prompt rules; `skills/__init__.py`: `learned.evidence`; tests in `tests/test_skills_learned.py`. No new environment variable, no schema change (`learned_ctx` is JSON).
