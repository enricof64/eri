## 111. Quality loop for big deliverables: clarify, plan, requirements ledger, review (2026-10-28, branch `feat/quality-loop`)

A large request (a plan, a project, a research with a document) could come back technically correct but
ignoring explicit requests («the real focus is X», «look at what already exists»), with nobody noticing. Four
generic pieces now apply to every big deliverable; nothing is specific to one kind of request. Module
`assist/quality.py` (heuristic, ledger, reviewer, table); wiring in `prompt.py`, `orchestrator.py`,
`ask_user.py`, `tools/background.py`, `longjob.py`, `artifacts/tool.py` and `artifacts/store.py`.

**1. Clarify first.** `prompt.CLARIFY_RULE` (constant) is in the system prompt when `ask_user` is offered (chat
clients only, §22; `system_prompt(..., clarify=True)`, also in `prewarm`), before the skills block, which stays
last, so the cached prefix holds: for large or ambiguous requests ERI checks that the direction is clear and
otherwise asks, with `ask_user`, as many focused questions as the task needs (typically 2-6, more only when truly
necessary, never padding; options when possible) before working; simple or clear requests are answered directly.
The `ask_user` description says the same. `ask_user` takes up to 8 questions (was 4; the app and the web chat
page through them) and `allow_other` (the free-text «Altro» field) defaults to true: the model sets it false only
for strictly closed choices.

**2. Autonomous long jobs.** The `piano_lavoro` description (§109) says when to choose it on its own (a complete
plan or project, «analizza tutto in dettaglio», a research comparing alternatives with a final document, a
report over many sources) and when not (quick questions, one action, one research, `delegate_task`). A light
server-side heuristic (`quality.big_request`: distinct keyword hits from `QUALITY_HINT_WORDS`, ≥ 2 hits or 1 hit
in a message of ≥ `QUALITY_HINT_MIN_CHARS`) adds `quality.HINT_BLOCK` to the **user message** of that turn
(never the system prompt) when `piano_lavoro` is offered, outside a long job, a Deep Search and «/lavoro». The
hint suggests clarifying or planning and says the model decides; «/lavoro» stays the explicit force.

**3. Requirements ledger.** At the start of a big deliverable one base-model call (`model_default`, ≤ 900
tokens) extracts the explicit requests from the conversation's user messages (last 12, long-job entries
excluded): `[{req, weight: high|normal, quote}]` (≤ `QUALITY_LEDGER_MAX`). `high` when the person marks it as
the focus («il vero focus», «soprattutto», «importante»…), repeats it or writes it in capitals; the server also
upgrades the weight when the quote has a focus word or an all-caps word. Long job: `piano_lavoro` stores the
user messages in the task's `meta.asks`; the job extracts `meta.ledger` once before the first subtask; the
synthesis prompt lists the requests («★» = high). Artifact: the ledger is extracted when the tool call
qualifies (below) and stored in `artifact_reviews` (artifacts store, `{artifact_id, version, record}`) with the
review.

**4. Reviewer pass.** Qualifying deliverables: an `artifact` **create** of type `markdown` of at least
`QUALITY_MIN_CHARS`, or the markdown artifact of a long job's synthesis (its turn carries the job's ledger;
subtask turns are never reviewed). One critic call on `model_deep` (thinking on, `QUALITY_REVIEW_TOKENS`)
grades the draft against the ledger and a fixed rubric (alternatives compared when asked to research; tests or
done criteria per phase for plans; risks; licenses when reusing code; no invented facts; requested format and
language) and returns `coverage` and `gaps`. When a gap is `high`, or a `high` requirement is not `ok`, one
revision call (`model_default`, `QUALITY_REVISE_TOKENS`) rewrites the document; a truncated or much shorter
rewrite is discarded. A «Richieste coperte» table (requirement → where → ✅/⚠️/❌, «★» on high items) is
appended to the stored content. Caps: 1 review + 1 revision per deliverable, the whole pass within
`QUALITY_BUDGET_S` (on timeout or error the draft is stored unchanged); a draft that already has the table is
never reviewed again, and the same draft twice in a turn is reviewed once. A status line «Ricontrollo che copra
tutte le tue richieste…» is shown meanwhile. Updates of an artifact and plain-text answers are not reviewed.

Extra cost per qualifying deliverable: 1 short base call (ledger) + 1 reasoning call (review) + at most 1 long
base call (revision), i.e. 2-3 LLM calls, typically one to a few minutes on the local model.

| Variable | Default | |
|---|---|---|
| `QUALITY_LOOP` | 1 | ledger + review (0 = off; the tests run with 0) |
| `QUALITY_REVIEW` | 1 | reviewer + revision (0 = ledger only, still shown to the long-job synthesis) |
| `QUALITY_HINT` | 1 | the per-turn hint for big requests |
| `QUALITY_HINT_WORDS` | built-in list | comma-separated keywords; `word*` = prefix |
| `QUALITY_HINT_MIN_CHARS` | 150 | message length for a single keyword hit |
| `QUALITY_MIN_CHARS` | 2500 | markdown artifact length that triggers the review |
| `QUALITY_LEDGER_MAX` | 12 | requirements kept |
| `QUALITY_REVIEW_TOKENS` / `QUALITY_REVISE_TOKENS` | 8000 / 8000 | generation budgets |
| `QUALITY_TIMEOUT_S` | 300 | per review/revision call |
| `QUALITY_BUDGET_S` | 600 | whole pass (the artifact tool's timeout is 10 s + this) |

