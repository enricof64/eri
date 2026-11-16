## 168. ERI improves itself: weekly review, proposals, eval cases from real failures (2026-11-06, branch `feat/self-improve`)

**Why.** Every piece existed — «Non va» diagnoses and tickets (§152), learned procedures (§159), the on-demand eval (§162), «Assegna a ERI» and the PR through the GitHub App (§85, §88/§89) — but nobody read them together: a recurring problem stayed a pile of one-off tickets, and the eval set grew only by hand. The owner wants the loop closed, weekly and quiet, with GENERAL fixes, and his only job to merge. Code: `brain-assist/assist/selfreview/` (`collect.py`, `review.py`, `evalcases.py`, `store.py`, `routes.py`), the job `self-review` in `jobs.py`, one line in `tickets/eri_work.task_text`; web `mem0-dashboard/js/chat/self-review.js` + `js/tabs/self-review.js` (Impostazioni → Chat), `nginx.conf`.

### 168.1 Schedule and modes

- **Job.** `POST /v1/internal/jobs/self-review` from the host cron like the other jobs (P9 §4.4), e.g. every 15 minutes: it runs the review of each person whose weekly moment has passed and who has no scheduled review since that moment (a server down at that time catches up later in the week). People considered: those with settings, those who ever sent a «Non va», the install's primary user. Params: `dry_run` (forces a dry run), `force` (ignores the schedule, not `off`), `users`.
- **Modes** (per person, `SELF_REVIEW_MODE` the default): `off`; **`dry_run` (default)** — evidence, grouping and the one model call run and the report is kept, but no ticket, no pending eval case, no notification; `on`.
- **When.** Per person day and time, default `SELF_REVIEW_DAY` = 6 (Sunday; 0 = Monday) and `SELF_REVIEW_TIME` = 18:00, in the install's time zone.

### 168.2 Evidence and deterministic grouping (`collect`)

Window: the last `SELF_REVIEW_DAYS` (7) days. No model call here.

- **«Non va»**: the person's reports diagnosed in the window (`feedback.store.done_since`): the verdict's category, cause, fix, severity, `procedure`/`skill` (§159), and for `tool_error`/`timeout` the first failing tool of the stored trace.
- **Eval**: the failed cases of the person's latest run in `EVAL_DIR/runs/` (`user` = the person) started within `SELF_REVIEW_EVAL_DAYS` (14). A case's family comes from its first relevant failed check: `error` → `tool_error`; `tool`/`tools_any`/`no_tool(s)`/`agent` → `routing`; `clarify` → `ux`; numbers/contains/judge → `retrieval` when the answer used a document tool, else `reasoning`; `max_ms` → `timeout`.
- **Limits** of the person's recorded answers (`meta.trace`, §152; not the in-memory log ring, which a restart empties): the loop guard stopping a tool (`loop_guard`) and tool calls that failed with a timeout (`timeout`), once per tool and answer.
- **Key.** The family; for `tool_error`, `timeout` and `loop_guard` also the tool (`timeout:web_search`). Nothing finer: problems are kept general on purpose.
- **Recurring** = at least `SELF_REVIEW_MIN_EVIDENCE` (3) items from at least `SELF_REVIEW_MIN_SOURCES` (2) distinct conversations or eval cases (one conversation looping five times is a one-off). The others are listed as `isolated` in the report. At most `SELF_REVIEW_MAX_PROPOSALS` (3) per week, heaviest first (items, high-severity items, distinct sources).

### 168.3 One model call, background lane

Only when there is at least one recurring problem: one `llm.chat` on the background lane, no tools, strict JSON schema `weekly_review` (`problems[{key, title, problem, hypothesis, kind: code|config|skill}]`), `SELF_REVIEW_MODEL` (default: the default model), `max_tokens` 2000, `SELF_REVIEW_TIMEOUT_S` (240), input ≤ `SELF_REVIEW_INPUT_CHARS` (12 000: evidence lines are dropped first), the evidence redacted (§152) and wrapped as untrusted data. The prompt asks for Italian texts and a GENERAL fix (a rule, a tool behaviour, a limit, a check), never one for a single question. A failed or unusable answer → texts from the evidence (family name, the most common cause and fix). A group whose «Non va» reports mostly carry a procedure is `skill` even if the model says `code`. The report keeps the call's model, ms and tokens.

### 168.4 Proposals: ONE ticket per problem

Live mode, in the person's «Non va» project (`feedback_project`, §152), AS the person through mem0-api's internal door (`via=eri:review`):

- **New**: `Miglioramento proposto: <title>`, type `feature` (`task` for a skill update), labels `eri-miglioramento` + family (+ `procedura`), priority `high` only for a high-severity problem with twice the minimum evidence, `Idempotency-Key: eri-review-<person>-<key>-<ISO week>`. Body (Italian): how many occurrences in how many sources; «Problema»; «Ipotesi di correzione generale» (for `skill`: update the procedure «X» in Studio → Skill, not code); **«Verifica»** — one `docker exec -w /app brain-assist python -m assist.eval run --set S --case … [--compare RUN]` per set, with the failed eval cases of the group (compared with the run where they failed) and the approved eval cases born from its reports (168.5), or the advice to add a case first when none covers it; «Evidenze» (≤ 8 lines: «Non va» with `brain://chat/…` and its ticket, eval case and run, limit); «Per ERI Code» (fix it in general, copy «Verifica» into the PR description, never merge).
- **Again next week**: the same key while its ticket is still open → a comment («Revisione settimanale …: il problema si ripresenta», the new evidence, the command) instead of a second ticket; a closed (done/cancelled) or deleted ticket → a new one. `proposals` keeps key → ticket and the number of weeks.
- No project, or refused → the proposal stays in the report (`ticket.skipped`).
- **Hand-off.** Nothing is assigned: «Assegna a ERI» on the ticket is the owner's tap (§85). ERI Code's first message for a ticket labelled `eri-miglioramento` gains one line (`code/texts.task_self_improve`): general fix, the PR description must contain the ticket's «Verifica» (command and expected cases), no merge. The PR itself goes through the existing draft-PR approval (§25.10, §88).

### 168.5 Eval cases from real failures (`evalcases`)

For each «Non va» report of the window, deterministic, no model: the chat shows the right answer when a later assistant answer is followed by a short confirmation of the person («esatto», «giusto», «sì», «ok», «perfetto», …, not a correction, and that answer was not reported itself), or else the person's message right after the wrong answer is a correction (`skills.learn.CORRECTION`). The proposed case: the question (the reported answer's parent message), up to 4 earlier messages as `setup`, `expect.numbers` = up to 3 numbers (two digits or more) of the right answer that the wrong one did not state, a `judge` rubric quoting the right answer (≤ 600 characters), category `feedback-<verdict category>`, `source {feedback_id, conversation_id, kind: confirmed|correction}`. No expected number → no proposal (a case without deterministic checks always fails a run without `--judge`). One proposal per report, ever. It is stored `pending` (live mode only); «Aggiungi ai test» appends it to `EVAL_DIR/cases/<SELF_REVIEW_EVAL_SET>-<person>.json` (default `feedback-<person>`, created with `user` and client `app`; id made unique; the set validated before writing) — server data only, never the repository; «Scarta» rejects it. An approved case is then listed in the «Verifica» of its problem's ticket.

### 168.6 What the person sees

- **One notification per week** (live), Italian, `category=job`, `source=self_review`, `type=self_review`: title «Revisione settimanale di ERI», body «Questa settimana: N risposte segnate «Non va», K problemi ricorrenti, P proposte pronte[, E casi di test da approvare].» with a deep link to the ticket (one) or the project (several). Nothing when there was no report, no problem and no pending case.
- **Web, Impostazioni → Chat** (under «Progetto per le segnalazioni «Non va»»): «Revisione settimanale di ERI» — mode, day, time; the latest review (when, mode, the digest line, problems with occurrences and ticket); «Prova adesso» (a dry run in the background); «Casi di test dalle tue correzioni» with «Aggiungi ai test» / «Scarta». Web-first: the apps get the notification and the tickets (§84/§85 already on Android); this section has no app copy.
- **API** (a person's identity; nginx forwards exactly these paths):

| Method and path | |
|---|---|
| `GET /v1/self-review` | `{settings {mode, day, time, custom, defaults, next}, latest {id, status, mode, trigger, started_at, finished_at, report}, running, eval_cases[{id, status, question, numbers, reference, kind, conversation_id, set, case_id}]}` |
| `PUT /v1/self-review/settings` `{mode?: ""\|off\|dry_run\|on, day?: -1..6, time?: ""\|HH:MM}` | `""` / `-1` = back to the server default |
| `POST /v1/self-review/run` `{dry_run?: true}` | 202; a live run only when the mode is `on` (409 `self_review.not_on`); 409 `self_review.running`; at most one manual run per `SELF_REVIEW_MANUAL_GAP_S` (600 s, 429 `self_review.too_soon`). A manual run does not count as the week's scheduled one |
| `POST /v1/self-review/eval-cases/{id}` `{decision: approve\|reject}` | `{eval_case}`; another person's id → 404 `self_review.eval_case_not_found` |

### 168.7 Store and environment

`SELF_REVIEW_STORE` (`/data/self_review.sqlite`): `settings`, `reviews` (the last 12 per person, with their report), `proposals`, `eval_cases`. Env (defaults): `SELF_REVIEW_MODE` (`dry_run`), `SELF_REVIEW_DAY` (6), `SELF_REVIEW_TIME` (18:00), `SELF_REVIEW_DAYS` (7), `SELF_REVIEW_MIN_EVIDENCE` (3), `SELF_REVIEW_MIN_SOURCES` (2), `SELF_REVIEW_MAX_PROPOSALS` (3), `SELF_REVIEW_EVAL_DAYS` (14), `SELF_REVIEW_MODEL`, `SELF_REVIEW_TIMEOUT_S` (240), `SELF_REVIEW_INPUT_CHARS` (12 000), `SELF_REVIEW_MANUAL_GAP_S` (600), `SELF_REVIEW_EVAL_SET` (`feedback`). Deploy: one host-cron line `*/15 * * * * … cron-job.sh self-review` (not in this PR).

**Not in this PR.** Auto-assigning a ticket to ERI or merging anything; including other people's reports in a person's review (each person reviews only their own chats); an app screen for the section; applying a skill update automatically (§159 already saves procedures from each «Non va»; the weekly ticket proposes the update).

**Tests.** `brain-assist/tests/test_self_review.py` (grouping: distinct sources, general keys, procedure majority; eval check → family, latest run per person and age; limits from recorded answers; dry run by default: one summary call, no ticket, no push; live: one ticket with «Verifica», the eval command and «Per ERI Code», the digest and its deep link, next week a comment instead of a second ticket, a closed ticket replaced; no project; a procedural problem as a skill update with fallback texts when the model fails; nothing to say → no model call and no push; digest wording; eval case from a confirmed correction, once, approved into the server set and scoring right/wrong answers; no case without the right answer, a correction alone, a reported later answer ignored; dry run stores no case; schedule and catch-up, `off`; the job runs only who is due; the routes and another person's case; ERI Code's task line), `mem0-dashboard/tests/self-review.test.mjs` (settings patch, view, nginx route).

