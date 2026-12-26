# Unified schedules v2: every recurring job manageable from one place, with a delivery channel per job

Status: design only, nothing built, no flag, no behaviour change. Date: 2026-12-11. Scope: `brain-assist` (scheduler, jobs, notify), the Scheduled tasks screens of the web dashboard and of the apps, the host crontab file that calls the job runner.
All names, times and amounts below are invented or generic; no real address, number or account appears here.

## 0. Summary

The owner's requirement: every recurring job that messages a person must be manageable by that person **without code**: when it runs, what it asks, who executes it (an agent, or a crew when several agents are needed), where the result goes (push, chat, WhatsApp, mail with typed recipients) and **what it is allowed to do**. A job is just: name, prompt, date or recurrence, executor, delivery, capability class. No templates for now.

What exists (verified in the code, section 2): a general scheduler (SPEC §20) that already has the schedule, the prompt, the agent or crew, the notify policy and a UI, **but** a fixed delivery (a chat plus a push of category `job`) and read-only tools. Next to it, two daily messages the owner cannot find (the morning briefing and the ERI News newsletter) are **hard-coded host cron jobs** whose per-person times live in two unrelated settings pages. Six more fixed jobs and about a dozen in-process workers complete the picture.

The owner's decisions (2026-12-11, section 9) shape the plan: a job **never** changes the person's data, money, mail or systems without a tap, but may, unattended, take low-risk reversible **inbox actions** (open a ticket assigned to an agent, create a task or reminder, write a note); mail goes out from the assistant mailbox to addresses the owner types; the PDF travels with the mail; every job, the migrated briefing and news digest included, gets an **exact-time** schedule; one **Automazioni** screen; the finance weekly review comes last and is, until then, a plain job the owner creates by hand.

The plan (sections 6 and 7), in dependency order, each phase independently releasable behind an off-by-default switch, none changing a message a person receives today:

1. **See**: one read-only list of every job with a link to where it is edited.
2. **Route**: a `delivery` list per schedule (push, chat, WhatsApp, both).
3. **Capability classes**: `read` / `inbox` / `propose`, with an explicit allowlist of tools per class.
4. **Exact time and system jobs**: the scheduler gains per-person exact-time rows; `briefing` and `news-digest` become system jobs, in shadow first.
5. **Mail and PDF**, **crew cost control and the news tool**, **the Automazioni screen**, and last the finance weekly review.

Total about 29 agent-days over nine phases (section 7); the first two are about 3.5 agent-days and are the recommended first release.

## 1. Requirement, restated as testable sentences

| # | The person can... | Today |
|---|---|---|
| R1 | see every recurring job that can message them in ONE list, with next run, last result, who owns it | no: three lists (Scheduled tasks, Settings > Notifications/Agenda, Settings > News) and a crontab nobody opens |
| R2 | create a job from a form: schedule, prompt, executor, channel | partly: schedule, prompt, agent/crew yes; channel no |
| R3 | choose the executor among their agents and crews, and what the job may do | executor yes (crews partly, G7, G8); what it may do no (G5) |
| R4 | choose the delivery channel per job | no (one channel per notification category, for all jobs of that category) |
| R5 | trust that an unattended run cannot do harm or spend without limit | partly: read-only tools, caps per run; not for crews |
| R6 | the same on a self-hosted installation, with no code per job | yes for user jobs; no for the system jobs (host crontab + env) |

## 2. Audit: every recurring or proactive job (verified 2026-12-11 against `origin/main`)

How verified: `brain-assist/assist/jobs.py` (the `JOBS` registry), `internal.py` (`POST /v1/internal/jobs/{name}`), `main.py` (`_lifespan`: every in-process worker started), `schedules/` (runner, store, routes), `routines.py`, `news/`, `selfreview/`, `proactive/`, `code/scheduled.py`, `notify.py`, the host crontab file `brain-assist-jobs.cron` and its wrapper `cron-job.sh` / `run-job.sh`. «UI» = where a person edits it.

### 2.1 Host cron jobs (call `POST /v1/internal/jobs/<name>` with the service token)

| Job | Defined | Cadence | Who edits, where | Executor | Delivery | Per person? | Failure | Tools | Cost control |
|---|---|---|---|---|---|---|---|---|---|
| `briefing` | `jobs.py` + crontab | every 15 min, hours 6-10 | **the person**: Settings > Notifications (on/off, time) and the Agenda preferences (days, sections); operator: crontab | code gathers data, **one LLM call, no tools** | `notify()` category `briefing` (push by default, WhatsApp/both by category preference) + a post in the «ERI Agenda» chat + widget text | yes: time, days, sections, enable | a message no channel delivered is kept (`briefing_pending`) and retried on the next ticks without calling the model again; cron wrapper alerts the operator on ntfy, once per hour per job | none (data in code) | one background-model call per person per day; no cap |
| `news-digest` | `news/digest.py` + crontab | every 15 min | **the person**: Settings > News (editions `morning`/`evening`, time, on/off, content rules) | code selects and edits, **one LLM call, no tools** | message in the «ERI News» chat + ONE `notify()` category `briefing`; **no mail** (SPEC §96.4: «E-mail delivery: not yet») | yes | undelivered kept in `news_pending` and retried; an edition more than 3 h late is skipped | none | one call per edition; item caps per edition |
| `news-poll` | `news/poll.py` + crontab | hourly at :07 | the person enables ERI News; nothing else is editable | cheap model classifies items, bounded per run (120 items, 120 s) | none (feeds the stream) | yes | logged; wrapper alerts | none | per-run item and time caps |
| `compleanni` | `jobs.py` + crontab | daily 13:00 | **nobody in a UI**: recipients are the `BIRTHDAY_USERS` environment variable (default: the primary user only); time is the crontab | code + one LLM call per birthday | `notify()` category `reminder`, deep link to contacts | no: global time, recipient list by env | wrapper alert | none | one short call per birthday |
| `self-review` | `selfreview/review.py` + crontab | every 15 min (due test per person) | the person, **web dashboard tab only** (`/v1/self-review/settings`: mode `off`/`dry_run`/`on`, day, time); no app screen | code groups evidence, one call, may open internal tickets in `on` mode | one push, `notify()` category `job`, channel forced to `push` | yes | report kept even when nothing is sent | none | one call a week; mode `dry_run` by default |
| `mail-autoreply` (also reachable under its historical alias) | `mail_autoreply.py` + crontab | every 5 min | operator (environment: mode, allow and deny lists, the assistant mailbox); mail profiles in the web settings | at most one LLM call per mail, **no tools**, no Brain data | **outbound mail to third parties** from the assistant's own mailbox; `notify()` to the owner | per mailbox/profile | wrapper alert (cooldown 60 min) | none | one call per mail; send limits in the job |
| `matrix-monica` | `matrix/monica_sync.py` + crontab | daily 04:15 | operator (`MATRIX_MONICA_MODE`) | rules + model on allowlisted 1:1 chats | one daily counts-only report to the owner via `notify()` | owner only | wrapper alert | reads chats, writes facts (dry run by default) | bounded by allowlist |
| `retention` | `retention_calls.py` + crontab (wrapped in a health-check runner) | daily 06:20 | operator (`RETENTION_MODE`) | code | none | per person days read from mem0-api | wrapper alert | none | none |
| `agents-backup` | `agents/backup.py` + crontab | daily 03:23 | nobody (automatic) | code | none (files in the person's own Nextcloud) | yes | wrapper alert | none | none |

Registered in `JOBS` but **not in the crontab file**: `mail-triage` (off by default), `notify-digest`, `notes-mirror` (only with `NOTES_MIRROR_ROOTS`), `proactive` (a manual tick).

### 2.2 In-process workers (started in `_lifespan`, no host cron)

| Worker | What it sends | Who edits, where | Notes |
|---|---|---|---|
| **User schedules** (`schedules/`, SPEC §20) | the result of a prompt: a chat message in the system project «Scheduled tasks» + `notify()` category `job` | the person: Scheduled tasks (web Chat tab; Android Scheduled panel; list, create, edit, run now, history) | the target of this design, details in 2.3 |
| **Routines** (`routines.py`, SPEC §106.2) | create a ticket, wake an agent on it, comment the answer; push to the project's people | project members with edit rights: the project's Routines (work spaces) | **same table** as user schedules (`kind='routine'`), same claim/misfire logic; a project in budget hard stop skips |
| **Autonomous agent «alarm clock»** (SPEC §264, §425) | the agent reports into **its own home chat** instead of the schedule's chat | the agent's edit screen | a schedule whose agent has autonomy `read`/`propose`/`act`; per-agent daily-run and monthly-token caps (`stops: unattended`) |
| **Scheduled ERI Code sessions** (`code/scheduled.py`, SPEC §803) | a code session started in Plan mode, outcome notified | ERI Code | **separate SQLite**, off by default (`CODE_SCHEDULES=1`), local models only, freeze window |
| **Proactive engine** (`proactive/`, SPEC §164) | rule-filtered alerts and a digest (mail, documents, calendar, infra events) | the person: Proactive preferences | tick every 60 s, stage 1 without a model; digest flushed at the person's slots (`notify_digest`, SPEC §775) |
| **Agent triggers** (`agents/triggers.py`, SPEC §426) | wake ONE agent on a signed webhook, event or mail | the person (per agent) | `AGENT_TRIGGERS_ENABLED` off/shadow/on, off by default |
| **Follow-ups** (§48), **timers** (§33), **check-ins** (ERI Health, re-asked until answered), **notes pushes** (§188.2), **ticket notifier** (§59), **shared lists** (§36.9) | one-shot or event-driven messages the person asked for in conversation or that a collaborator caused | created in chat or in the feature; no central list | not «recurring jobs» in the product sense, but they all message the person |
| Housekeeping: trash purge, memory-end sweeper, background jobs (`bgtasks`), calls worker, ephemeral sweeper, approvals sweeper, alias check | nothing (or an operator log) | nobody | listed for completeness; no user-facing message |

Outside `brain-assist` (operator only, not user messages): the Second Brain ingest every 6 hours, the nightly graph refresh, backups, image-update notices and the home-automation watchdog. They alert the operator through a push topic; they stay out of this design.

### 2.3 Anatomy of the general scheduler today (SPEC §20, §424, §264)

- **Record**: `ScheduleIn {name, prompt, schedule: daily|weekly|hourly|cron, agent_id, notify: always|failure|never, conversation_id, project_id, checks, model_override}`; stored in `schedules.sqlite` (`schedules`, `schedule_runs`, `schedule_cursors`). `agent_id` is empty (ERI), a custom agent id, or `crew:<crew id>` (`crews/schedule.py`, SPEC §854.5).
- **Scheduling**: one in-process worker; a due slot is claimed with a conditional update **before** running (a restart can neither lose nor double a slot); a late slot runs once within `SCHEDULES_MISFIRE_GRACE_S` (1 h), else `missed`. Minimum interval 15 min, 20 schedules per person.
- **Run**: appends the prompt to the schedule's chat, runs the agent loop (max `SCHEDULES_MAX_STEPS` = 10 steps, timeout default 300 s, hard max 1800 s) on the **background lane** with the schedule model, posts the answer (cut at 8000 characters), then notifies.
- **Tools**: `BG_TOOLS` only (Brain, tasks, calendar, contacts, home state, weather, web search, mail read/search/triage, documents count/list, a network-less `python`) plus the person's MCP tools; an MCP tool that writes is **not executed unattended**: it becomes a phone approval. With a private-data tool in the run, `read_url` and the browser are removed (`egress.unattended_tools`); `web_search` stays.
- **Agent autonomy** (`read` / `propose` / `act`): read-only agents are offered only tools the server declares read-only; `propose` and `act` behave the same today (every write becomes a proposal). **No unattended run writes anything on its own.**
- **Reliability** (flag-gated, SPEC §424): overlap protection, catch-up, back-off with jitter after failures, one notice per failure streak, «checks before the model» (the run is skipped when nothing changed), wait for a person's turn before running.
- **Cost**: per-run steps, runtime and (for autonomous agents) token caps; per-agent daily runs and monthly tokens; per-project budget in work spaces; no per-schedule monthly budget.
- **UI**: web dashboard Chat tab and the Android chat «Scheduled» panel (SchedulesScreen/SchedulesArea): list, enable switch, create/edit with time presets and a preview of the next runs, notify policy, run now, history, open the result chat.

### 2.4 Delivery: what is real today

| Channel | Real sender | Reachable from a schedule today? |
|---|---|---|
| **Push** (UnifiedPush/ntfy for Android, Web Push for browsers, APNs for the iOS apps) | `notify._push_channel` | yes, always (`notify=always|failure`) |
| **Chat** (a message in a conversation) | history store; every scheduler run posts one | yes, always (even with `notify=never`) |
| **WhatsApp** | `notify._send_whatsapp` -> `channels/whatsapp.py` `send_text` -> `wa-bridge`; **only to the person's own chat** from the identity map | **only indirectly**: the person's notification preference for category `job` can be set to `whatsapp` or `both` (Settings > Notifications), and then **every** schedule goes there; not per job. Work-space runs never go to personal channels; approvals never go to WhatsApp |
| **Mail** | `himalaya.send_raw`; from the assistant's own mailbox only for the auto-reply job; from a person's mailbox only with a `SendAuthority` minted by the person's own click (SPEC §263 composer card) | **no** |
| **ERI Messaggi** (Matrix) | none: Matrix is inbound (bridges, monica sync); `notify()` has no Matrix channel | no |
| **Voice / call** | crew slot `notify` enum has `call` but SPEC §854.13 says only `push` acts | no |

`notify()` already takes `channel` (`push|whatsapp|both`) and `category` per call and falls back to the other channel when one fails; the scheduler simply never passes `channel`.

## 3. Gaps against the requirement

| # | Gap | Evidence | Severity |
|---|---|---|---|
| **G1** | **Two daily messages are not discoverable.** Briefing: Settings > Notifications (time, on/off) and Agenda preferences (days, sections). News: Settings > News (editions). Birthdays: environment variable. The crontab is the only place that shows cadence. None of it appears in Scheduled tasks. | sections 2.1, 2.3 | high (the owner's report) |
| G1b | Inconsistent window: the crontab ticks the briefing at hours 6-10 (last tick 10:45) while the Agenda preferences accept times up to 11:00; a time between 10:46 and 11:00 can never fire. Verify before relying on it; the fix is part of the migration (the system job knows its window). | `brain-assist-jobs.cron`, `agenda/prefs.py` `WINDOW` | low |
| **G2** | **No delivery channel per schedule.** One category preference decides for all jobs. | `schedules/runner.py` calls `notify.notify(..., category="job")` with no `channel` | high |
| **G3** | **No mail delivery** for any job (the newsletter says «not yet»). The infrastructure to reuse exists: the assistant mailbox, `mail_attachments` and `convert_file` (section 5.1). | SPEC §96.4, `himalaya.send_raw` rules | high |
| G5 | **No per-job capability class.** The autonomy level lives on the agent, not on the job; `act` is `propose` in practice; there is no unattended «inbox» class (open a ticket, create a task, write a note) that does not need a phone approval for something harmless and reversible. | `runner.py` `AUTONOMOUS_NOTE`, `agents/autonomy.py` | high (decision D1) |
| G6 | **System jobs are invisible and uneditable in the scheduler**; two of them keep per-person state in a JSON state file (`briefing_sent`, `briefing_pending`, `news_pending`) that a new scheduler must respect. | `jobs.py` `_load_state` | high for migration |
| G7 | **Crew as executor is partial.** A crew with a semi-auto/full-auto member, a remote member or a human gate **cannot** be scheduled (correct). A scheduled crew run records **no tokens, steps or tools** (`steps, used, model = 0, [], None`), ignores `model_override`, checks and the autonomy caps, and its time limit is the schedule's. So it is the one executor with no cost control. | `crews/schedule.py`, `runner.py` | high before crews become the default executor |
| G8 | **«Ask ERI News» has no executor.** ERI News is a job plus a stream (`/v1/news`); there is no read tool or agent preset an agent or crew can call to get recent items by sector. ERI Finance does have `news_for_holdings` (providers, per holding). | no news tool in `tools/`, the preset list has `eri-finance` only | high for the finance example |
| G9 | **ERI Finance from an unattended run is unverified.** The finance tools need the caller's Wealthfolio and the `x-second-brain` connector; a scheduled principal is a snapshot (`schedule:<id>` token name). Needs a spike. | `mcp_client`, finance SPEC §870 | medium |
| G10 | **The Finance screen shows no agent output.** `FinanceScreen` (Brain app, `core/brainshell`, reached from `AppSections`) is read-only: net worth with history and period chips, groups share bar, accounts list with freshness; source `GET /v1/finance/overview` + history (`services_app.py`), subtitle «Wealthfolio · read only». I found no «beta» flag in the app code, only the subtitle; the web zone is the same net-worth list (finance-evolution §2). A report has no place to land except a chat. | `FinanceScreen.kt`, `services_app.py` | medium (section 5.3, last phase) |
| G11 | **Per-person job settings are spread over surfaces:** self-review has a web tab and no app screen; birthdays have none. | 2.1 | medium |
| G12 | **Self-hosters** get the same scheduler, but the system jobs need a hand-edited crontab line each (the installer's docs list them) and per-job environment variables. | 2.1 | medium |
| G13 | **Observability**: `schedule_runs` records tokens only when checks or autonomy are on; no per-job cost view; the system jobs' history is only in `jobs_state.json` (`/v1/internal/status`, operator token). | `store.py`, `jobs.last_results` | medium |

## 4. Target design

### 4.1 One record, three kinds of executor

Keep the `schedules` table and the claim/misfire/recovery engine (it is the reliable part). Add columns (all additive, defaults reproduce today):

| Column | Meaning | Default |
|---|---|---|
| `kind` | `task` (today), `routine` (today), **`system`** (new) | `task` |
| `executor` | `eri` (default agent), `agent:<id>`, `crew:<id>`, **`builtin:<name>`** (a registered handler: `briefing`, `news_digest`, `birthdays`, `self_review`) | derived from today's `agent_id` |
| `delivery` | JSON list, see 4.2 | `[{"channel":"push"},{"channel":"chat"}]` = today |
| `capability` | `read`, `inbox` or `propose` (section 4.3); tied to the agent autonomy levels | `read` |
| `budget` | `{max_steps, max_runtime_s, token_cap, max_runs_per_month}`; absent = server caps | null |
| `schedule_source` | for system jobs: `own` or `prefs:agenda` / `prefs:news`: the time, days and on/off are **read from the person's existing settings at run time**, so the old settings pages keep working and stay the source of truth | `own` |
| `at` | exact local time of day for `daily`/`weekly`, as today for user jobs (`time`); **new for system jobs: one row per person with `next_run` = that person's time** | n/a |

A `builtin` executor calls the **existing** handler (same state file, same fallbacks, same single LLM call, no tools). This is the key choice: a briefing is deterministic data plus one summarising call; rewriting it as a free agent prompt would change what the person receives and cost more tokens. System rows are per person (materialised from the preferences), `owner`-scoped, visible and pausable by the person, **not deletable** (disabling = the preference's «off»), and not editable in prompt or executor.

### 4.2 Delivery

`delivery` is an ordered list of sinks, each `{channel, format, to}`:

| Channel | Target | Format | Safety |
|---|---|---|---|
| `chat` | the schedule's chat (today) or the agent's home chat | full text | none new |
| `push` | the person's devices | title + first lines + deep link | none new |
| `whatsapp` | the person's own WhatsApp chat | full text up to a cap, else first lines + deep link; no attachments | uses `notify(channel="whatsapp")`; never for work-space runs; refuses when `wa-bridge` has no identity for the person (the run records «not delivered: no WhatsApp identity», chat still delivered) |
| `mail` | **addresses the owner typed when creating the job** (section 5.1), sent from the assistant mailbox | text body + the report as a PDF attachment | recipients fixed at creation, never chosen or changed by the model |
| `matrix` (later, not planned) | the person's own ERI Messaggi room | text | needs a send API in the Matrix layer |

Rules: `chat` is always present (history, audit); sinks are **independent** (one failing never blocks another, as `notify` already does); the run row stores per-sink outcome (`schedule_runs.delivery`: ok/error per channel); `notify: failure` still means «only on failure» for the push; the category preference remains the default when a job has no explicit list, so nothing changes for existing rows.

### 4.3 Capability classes: what an unattended job may do

Three classes per job, tied to the existing agent autonomy levels (SPEC §264); the **effective** class of a run is the **lower** of the job's and the agent's level (a job can never exceed its agent; an agent set to `read` caps the job at `read`).

| Class | Autonomy level | May do, unattended | Everything else |
|---|---|---|---|
| `read` (default) | `read` | read-only tools only (`BG_TOOLS`, the person's MCP tools that declare `readOnlyHint`) | not offered |
| `inbox` | new level `inbox`, between `read` and `propose` | `read` **plus** the **inbox allowlist** below: low-risk, reversible, internal, visible to the person | a write outside the allowlist becomes a proposal, as for `propose` |
| `propose` | `propose` (as today) | read + any write tool, **none executed**: each becomes a proposal row the person approves on the phone | - |

`act` stays as it is today (behaves as `propose`) and is **not** a job class. Direct execution of an irreversible action unattended does not exist in this design.

**The inbox allowlist** (documented, enforced in code by tool name, one test per entry; a tool not on the list can never run unattended):

| Tool | Effect | Why it is allowed | Guard rails |
|---|---|---|---|
| `task_add` (existing) | creates a task or reminder in the person's own list | reversible (delete the task), internal, shows in the person's inbox | per-run cap (default 5), `source: job:<id>` tag, never in a shared list unless the person is its owner |
| `journal_note` / the note-saving tool (existing) | writes a note in the person's own notes | reversible (the notes trash), internal | per-run cap, titled with the job name |
| `ticket_open` (new, built on the routines' ticket creation, SPEC §106.2) | opens a ticket in a project the person edits and **assigns it to an agent** (the Code agent or another); the agent investigates, verifies and posts a **proposed strategy**; the person is notified and resumes the ticket in a Code chat | reversible (close the ticket), the assigned agent itself runs at its own autonomy (read, or propose), so the ticket never merges or deploys | per-run cap (default 2), per-day cap per job, duplicate check (same title open = comment, not a new ticket), project must be one the person can edit |

Examples: a job that spots a bug opens a ticket for the Code agent; a job that reads an overdue notice in the mail creates the task «pay it tomorrow»; a job writes a note. **Never allowed unattended** (stay phone approvals, i.e. `propose`): sending or replying to mail, paying, editing Wealthfolio or any financial record, restarting or changing a service, deleting anything, sharing a file, controlling the home, posting outside ERI. The UI shows the class in plain words next to the job («reports only», «may create tasks, notes and tickets for you», «may prepare changes you approve»).

Runs record every inbox action (tool, arguments summary, resulting id) in the run history and in the undo log (SPEC §235) so the person sees and can reverse what a job did.

### 4.4 Where the person sees and edits everything

One screen, **Automazioni** (shown as «Automations» in English) (the existing «Scheduled tasks» panel renamed and extended; web, Android and iOS), three sections:

1. **My jobs**: the user schedules (today's list) + routines of their projects, with the new fields (executor, channels, capability class).
2. **System jobs**: briefing, news digest, birthdays, self-review, per-person rows, each with next run, last result, a switch, and an «edit» button that opens the **existing** settings page (phase 0), then the inline editor (phase 5).
3. **History**: one run list with the delivery outcome per channel and, when available, tokens.

Operator-only jobs (retention, backups, mail auto-reply, Matrix to Monica) are listed read-only in the operator's Settings > System, never in a person's list.

## 5. Safety, privacy and the three special cases

### 5.1 Mail delivery without a leak

Threat: a model-written body is sent to an address the model (or an injected document) chose; or secrets/PII go out in a body.

- **Sender** is the assistant's own mailbox (`MAIL_AUTOREPLY_ACCOUNT`, operator-set), never the person's personal mailbox (that needs the person's click, SPEC §263). A new `SendAuthority` class `schedule_delivery` lets exactly this path through `himalaya.send_raw`; nothing else gains it.
- **Recipients are typed by the owner when he creates the job**: free addresses (his own, a partner's, an accountant's), validated for syntax, **fixed at creation**, stored in the job, **never read from or changed by a model, a prompt, a tool result or a document**. The form shows them back on a confirmation step; **editing the list is a human action in the same form** and asks for the confirmation again. Any address that is not one of the person's own addresses (profile addresses, linked mailboxes) is flagged with a visible **«external address»** warning on the confirmation step and in the job's detail view. The run re-reads the stored list at send time; a job whose list is empty sends nothing.
- **Body and attachment in the same phase.** The body is the stored run text rendered by code into a fixed template (subject = job name; a footer «sent by your scheduled job X, edit it in Automazioni»); the model writes no headers, recipients or links beyond the text. The report goes as a **PDF attachment** produced by **reusing the existing infrastructure, not rebuilding it**: the run text is stored as an artifact (SPEC §18), `convert_file` / the converter service (SPEC §81, `CONVERT_URL`) renders it to PDF, and the mail card's attachment path (`mail_attachments`, `artifact_bytes`, SPEC §860) carries it with its size and count limits. No model-chosen file path ever; no arbitrary Brain document. Without a configured converter the mail goes with the body only and the run says so.
- **Limits**: per job and per person daily send cap, one retry, back-off; an address that bounces disables that recipient and tells the person in chat.
- **Work spaces**: a work-space run never mails (same rule as WhatsApp).
- **Privacy rules** (existing, unchanged): logs carry channel and outcome only, never the body or the address; the untrusted-data wrapping of §424 is unchanged; a run that read private data still loses `read_url` and the browser; the person's category policy (quiet hours, digest holds) applies to push, not to mail.
- **Self-hosters** need one setting: the assistant mailbox. Without it the mail sink is hidden in the form.

### 5.2 Write-capable runs

Settled by decision D1 (section 9) and specified in section 4.3: three classes, an explicit inbox allowlist, nothing outward or irreversible without a phone tap. Implementation notes: the allowlist is a frozen set checked in the unattended tool loop (`unattended.run`) **before** the tool executes, keyed by tool name and by the run's effective class; the same check backs the `propose` conversion of every other write, so there is one place to audit. The class of a run is read from the **stored** job and agent at every run, never from text.

### 5.3 The Finance screen and where an agent report lands

Today: `FinanceScreen` is a read-only dashboard fed by one overview call. It has no notion of a report.

Proposal (small, additive, aligned with the finance-evolution design, section 7): treat the report as a **Brain document of kind `report`** (the artifacts store of SPEC §18 already versions HTML/Markdown/chart content; a scheduled run creates an artifact «Weekly finance review, week N» with the text and any chart spec) **plus** the chat post. The Finance screen gets one card, **Reports**, listing the latest artifacts tagged `finance-report` with date and a share button (the screen already has a `ShareBar`), opening the artifact viewer. No new storage engine; if the finance-evolution tables land first, the card reads their `report` row instead. Report text carries the as-of date and oldest-source date for every figure (finance-evolution principle 2).

### 5.4 The example, end to end (the last step, built by the owner by hand)

The owner creates, by hand, as a plain job: name «Weekly finance review», Monday 08:00, executor a crew (lead ERI Finance, a news member, an opportunity member) or simply the ERI Finance agent, delivery chat + push + mail to the addresses he types, class `read` (or `inbox` if he wants tasks created). The prompt is his own text: portfolio analysis, comparison with indices, latest sector news from ERI News, one investment idea. No preset ships; no disclaimer is added to generated reports unless he writes one into the prompt.

- **Works as soon as the delivery phase ships**, with the single ERI Finance agent, push + chat + WhatsApp. Mail with PDF follows its phase. Asking «ERI News» needs the `news_recent` read tool (G8); until then ERI Finance's `news_for_holdings` and web search cover the news.
- The finance «Reports» card (5.3) and a ready-made crew come last, once the system exists (phase 9).

## 6. Migration of `briefing` and `news-digest` into the scheduler (exact time, no other change in what people receive)

Principles: the handler code and the per-person state file are **not touched**; the scheduler only becomes the caller. Idempotence is already guaranteed by `briefing_sent` / `news_sent` state, so even two callers at once cannot double-send.

| Step | What | Risk it removes |
|---|---|---|
| M0 | Registry + read-only «System jobs» list (phase 1). No behaviour change. | none |
| M1 | **Exact-time engine** (phase 4): per-person rows whose `next_run` is computed from the person's preferences (time, days, on/off, timezone, DST) and recomputed when the preference changes; a late slot runs once within the misfire grace. The handler is called with the person's id and `mode=now` semantics for that person only. Built and tested **without** switching anything on. | wrong next-run maths, DST |
| M2 | **Shadow**: `SYSTEM_JOBS_SHADOW=briefing,news_digest` makes the scheduler, at each person's exact slot, call the handler with `dry_run=true` and record «would send at HH:MM». A daily comparator reads the real outcome of the cron path (state file) and compares: same recipients, same day, and the exact slot is **not later** than the tick that actually sent. Divergences are logged and shown in the operator status. At least 7 days including a weekend and a day with no appointments. | wrong due-test, a missed person |
| M3 | **Cutover per job**: `SYSTEM_JOBS_LIVE=briefing` (then `news_digest` a week later). The scheduler sends at the exact slot; the crontab line is commented (kept, with a dated comment), not deleted. **Messages now arrive at the minute instead of up to 15 minutes after** (the owner's decision D3); a time between 10:46 and 11:00 now fires (closes G1b). Operator alert «no system-job tick in 30 min inside the window». | scheduler outage = no briefing |
| M-fallback | The 15-minute tick stays available as the migration shortcut and as a fallback: `SYSTEM_JOBS_MODE=tick` makes the scheduler call the handler every 15 minutes with the existing per-person due test, exactly like cron. It is the first step of a cutover if the exact-time engine is not ready, and the automatic fallback if a row's `next_run` is found stale. | exact-time bug in production |
| Rollback | unset `SYSTEM_JOBS_LIVE` + uncomment the crontab line; the state file is shared, so no duplicate and no gap. Rehearsed in M2. | - |

Tests: handler outputs compared with golden fixtures before and after; one due-test table (time, days, `sent`, `pending`) shared by the cron path, the tick mode and the exact-time rows; restart between claim and delivery; a person with `briefing_enabled=false`; a time between 10:46 and 11:00; delivery failure then retry; preference changed after the row was scheduled; a fake clock across the DST change; the comparator itself with injected divergences.

## 7. Phases (agent-days = one agent working a day, tests and review included)

Every phase ships behind its own off-by-default switch and can be released alone; none changes behaviour until its switch is turned on. Files named are the ones a phase **owns**; phases that own disjoint files can be built in parallel.

| Phase | Deliverable | Agent-days | Depends on | Owns (main files) |
|---|---|---|---|---|
| **1 See** | `GET /v1/schedules/system` registry of system jobs per person (cadence, next due, last outcome, link to the existing settings page); read-only «System jobs» section; docs «where each message is configured» | 1.0 | none | new `schedules/system.py`, route in `schedules/routes.py`, UI list component |
| **2 Route** | `delivery` list on `ScheduleIn` and the table (push, chat, WhatsApp, both), per-sink outcome on the run, selector in the form (web, Android, iOS), SPEC subsection under §20 | 2.5 | none (1 helps UI) | `schedules/store.py` (columns), `schedules/runner.py` (delivery step), form components |
| **3 Capability classes** | `capability` on the job, level `inbox` in `agents/autonomy.py`, the inbox allowlist in the unattended loop, `ticket_open` tool, run-history record of inbox actions, class shown in plain words | 4.0 | none | `unattended.py`, `agents/autonomy.py`, new `tools/inbox.py`, `tickets/` glue |
| **4 Exact-time engine** (M1) | per-person exact-time rows, recomputation on preference change, DST, `SYSTEM_JOBS_MODE=tick|exact`, builtin executor wrapper that calls the existing handlers, no switch-on | 3.5 | none | new `schedules/system_rows.py`, `schedules/cron.py` (next-run maths), `jobs.py` (thin entry points only) |
| **5 System jobs shadow and cutover** (M2, M3) | comparator, shadow flag, cutover flags, operator alert, inline editor of time/days/editions in Automazioni | 3.5 (+7 days shadow, +7 for the second job) | 1, 4 | `schedules/shadow.py`, crontab example/doc, settings routes only to read the prefs |
| **6 Mail with PDF** | recipient field with confirmation and «external address» warning, `schedule_delivery` `SendAuthority`, fixed template, PDF via artifact + `convert_file` + `mail_attachments` (reuse), caps, bounce handling | 5.0 | 2 | `schedules/deliver_mail.py`, `himalaya.py` (one authority class), form component |
| **7 Crew cost control and the news tool** | token/step/runtime accounting for crew runs, `budget` enforcement, `max_runs_per_month`; read tool `news_recent`; spike: finance tools under a scheduled principal (G9) | 4.0 | none | `crews/schedule.py`, `crews/runner.py`, new `tools/news_read.py` |
| **8 Automazioni screen** | one screen on web, Android and iOS: My jobs, System jobs, History with per-channel outcome and tokens; routines and ERI Code schedules listed (engines stay separate) | 3.5 | 1, 2, 3 (4-7 add rows later) | UI components only (dashboard `chat/automation*.js`, Android `SchedulesScreen`/`SchedulesArea`, iOS equivalent) |
| **9 Finance last** | the Finance «Reports» card, a ready crew for the finance review, the report artifact kind; the owner's hand-made weekly job keeps working unchanged | 2.5 | 2, 6, 7, finance-evolution phase 2 | `FinanceScreen.kt`, artifacts tagging |

Total about 29.5 agent-days.

**Dependency order**: 1 and 2 first (the recommended first release, 3.5 days), then 3, 4 and 7 (independent), then 5 (needs 1, 4), 6 (needs 2), 8 (needs 1-3), 9 last.

**Safe to build in parallel** (disjoint files): {1} with {2} with {3} with {4} with {7} all at once (they touch `routes.py`/`store.py`/`runner.py` only in the small places marked below; the one shared spot is `schedules/runner.py`, owned by 2 and extended by 3 and 7: serialise those three merges, 2 first); {6} once 2 has merged, in parallel with 5; {8} UI-only, in parallel with 5, 6, 7 once 1-3 have merged. Phases 5 and 9 do not run in parallel with anything that edits `jobs.py` or `FinanceScreen.kt`.

**Risks**: double send during shadow/cutover (shared state file, comparator), exact-time maths and DST (property tests), an inbox action loop (caps per run and per day, duplicate check), a model-written recipient (impossible by construction, tested with an injection fixture), cost of crews before phase 7 (crews stay off as scheduled executors until it ships).

**Tests per phase** are listed with the phase in its SPEC subsection; the shared ones: scope isolation between people, flags off equals today (snapshot), restart in the middle of a run, one sink failing does not block the others.

## 8. Fit with the finance evolution design

The finance-evolution design (`docs/design/2026-12-finance-evolution.md`, open pull request old PR 1183 at the time of writing, branch `docs/finance-evolution`, design only) puts jobs in the **host cron through the job runner** (its section 8: nightly `data_health` and forecast refresh, hourly alert evaluation, morning digest, monthly envelope close, weekly consent and freshness check) and notifications through `notify()` with deep links. This design **does not conflict** and removes a dependency: those finance jobs should be registered as system jobs of the unified scheduler  instead of new crontab lines, so a self-hoster gets them without editing a crontab, and the finance owner of each person can pause them. Specific hooks (the finance review itself is the last phase, 9):

- The weekly review (phase 9, built by the owner by hand until then) is the first **user-facing** finance job and uses its tools (Phase 2 market-data and news items) and its principle «one engine, two faces»: the report is generated by the same tool functions the Investments screen uses.
- The finance news digest of its section 3.4 and the weekly review share `news_for_holdings`; a person who has both gets one combined mail only if they pick the review's mail sink; the digest stays a push.
- The «Reports» card (5.3) is the screen-side counterpart of the agent's analysis, consistent with its goal «give the agent's analysis a screen».
- Its decisions D1-D5 are independent of this design; the only coupling is that phase 9 lands after its Phase 2 so the report has the tools it names.

If old PR 1183 is not merged when phase 9 starts, phase 9 builds only against the merged market-data tools (SPEC §870) and the report degrades gracefully («not configured» lines).

## 9. Decisions (taken by the owner, 2026-12-11)

| # | Decision | Where it lands |
|---|---|---|
| **D1** | A job **never** changes the person's data, money, mail or systems without his tap. Unattended it **may** do low-risk reversible inbox actions: open a ticket assigned to an agent (which investigates, verifies and posts a proposed strategy, then the person is notified and resumes it in a Code chat), create a task or reminder, write a note. Anything outward or irreversible (send mail, pay, edit Wealthfolio, restart a service) stays a phone approval. Modelled as capability classes `read` / `inbox` / `propose`, tied to the autonomy levels of SPEC §264, with the allowlist explicit per tool. | 4.3, 5.2, phase 3 |
| **D2** | Mail: sender = the assistant mailbox; recipients typed by the owner at creation, fixed, never chosen or changed by the model, shown back for confirmation, with an «external address» warning; the PDF attachment ships in the same phase as the body, reusing `mail_attachments` and `convert_file`. | 4.2, 5.1, phase 6 |
| **D3** | Exact-time schedules for everything, including the migrated briefing and news digest; the 15-minute tick stays only as the migration shortcut and fallback; this also fixes the 10:46-11:00 hole. | 6, phases 4-5 |
| **D4** | One **Automazioni** screen: My jobs, System jobs, History. | 4.4, phase 8 |
| **D5** | The finance weekly review is the **last** step, after the system exists; until then the owner creates it by hand as a plain job. **No templates for now**: a job is name, prompt, date/recurrence, executor, delivery, capability class. No disclaimer lines in generated reports unless the owner asks. | 5.4, phase 9 |

## 10. Recommended first release

**Phases 1 + 2, about 3.5 agent-days.** They answer «where is it configured» the same week and let a job choose push, chat or WhatsApp. They change no existing message: phase 1 is read-only and phase 2's defaults reproduce today. Phases 3, 4 and 7 can start in parallel the same day.

## 11. Open points to verify while building

- Briefing window (G1b): confirm that a time in 10:46-11:00 is unreachable today; the exact-time engine removes it either way.
- Which tool name the note-saving entry of the inbox allowlist is (`journal_note` writes the journal; confirm the notes tool before phase 3).
- Scheduled principal and finance tools (G9): spike before the finance job is promised.
- WhatsApp text length cap and message splitting in `wa-bridge`.
- The «beta» flag the owner mentions for the Finance screen was not found in the app code; confirm which label is meant before the «Reports» card is added.
