## 162. Answer-quality eval on demand, pre-answer verification of numbers (2026-11-05, branch `feat/eval-verify`)

**Why.** Before a model change or a big PR there was no way to tell whether ERI answers the owner's real questions better or worse: only impressions. And an answer built on documents can state a wrong number with confidence (an annual percentage rate given as the nominal rate, one fee reported under another fee's name). The owner wants a command to run *when he decides* — no nightly run on dozens of questions — and a check of numbers only if it costs a few seconds.

### 162.1 Command

```
docker exec -w /app brain-assist python -m assist.eval run [--set NAME] [--case ID …] [--verify off|on|shadow] [--judge] [--compare RUN_ID]
docker exec -w /app brain-assist python -m assist.eval compare RUN_A RUN_B
docker exec -w /app brain-assist python -m assist.eval list | check [--set NAME] | rescore RUN_ID | verify-bench RUN_ID
```

No cron, no endpoint, no UI: it runs only when someone types it. Exit code 2 when the pollution check (162.3) finds anything. `rescore` scores a saved run again after an expectation was corrected (no model call).

### 162.2 Cases are data on the server, the mechanism is in the repository

- A set is `EVAL_DIR/cases/<name>.json|yaml` (`EVAL_DIR` default `<DATA_DIR>/eval`). A person's questions and expected answers live there only; `assist/eval/example_cases.json` shows the format with invented cases.
- A case: `question`, optional `setup` (earlier user/assistant messages put in the session), `device_tools`, `thinking`/`reasoning_level` overrides, `category`, and `expect`: `numbers` (value ± tol, label), `not_numbers` (a wrong value that must not appear), `contains` / `not_contains` (case- and accent-insensitive; a list item = any of), `tools` / `tools_any` / `no_tools` / `no_tools_at_all`, `agent` (a consulted agent by part of its name), `clarify` (asks a question: `ask_user` or a `?` in the last lines), `max_ms`. A free-text `judge` rubric is graded by the LLM only with `--judge` (off by default).
- Numbers are read in Italian, French and English notation (`1.234,56`, `1 234,56`, `2,50`, `1,234.56`; an ambiguous `1.234` counts both readings). A failed check prints the nearest numbers in the answer.
- Tools the router prefetched (weather, home state…) count as used: their result is already in the prompt.
- Output: per case pass/fail with the failed checks, totals per category, latency p50/p95 of the whole turn, prompt/completion tokens, the verification outcome; the run is saved in `EVAL_DIR/runs/<run_id>.json` (answer, tools, per-step tokens, and the tool results the answer used, for `verify-bench`). `--compare` / `compare` list regressions (pass → fail), improvements and latency changes by case id.
- Each case is ONE real turn of plain ERI for the set's user (`orchestrator.start_turn`, client `app` unless the set says otherwise), with that person's ERI Chat reasoning preference (`chat_prefs`) and the configured default model — the eval never picks its own model.

### 162.3 Read-only and never recorded (`channel["eval"]`, `assist/eval/policy.py`)

A previous test once landed in a person's Assist history. An eval turn therefore:

- has **no binding** (`start_turn`, like a consult sub-turn): no conversation, no messages, no context usage row, and so no end-of-conversation memory and no episode (`memory_end.note_turn` needs a recorded turn);
- runs only **read-only tools**: a built-in list (`policy.READ_ONLY`), MCP/OpenAPI tools whose *server* declares `readOnlyHint: true` (new `ServerTool.read_only`; the owner's risk override and preview steps do not count), and the set's `allow_tools` patterns. Everything else — `remember`, `home_control`, `mail_send`, `azione_server`, uploads, `artifact`, `timer`, `follow_up`, `deep_research`, `piano_lavoro`, `code_task`, `camera_look` (it wakes battery cameras)… — is refused in `_exec_tool` **before its handler**, so no approval card, push, job or write can start. The model reads «not executed — read-only mode» and the eval still sees which tool it chose (`denied` in the run). Consult sub-turns inherit the flag (it is in the channel).
- `estrai_da_documenti` runs the extraction in-process (`extract.run` without a conversation: no job row, no artifact, no notification) instead of queuing a background job.
- The session lives in the `python -m` process only, never in the server's `SESSIONS`; turn ids start with `eval-`, the token name is `eval` (ERI Code tools are not offered to it).
- After the run, every `*.sqlite` next to the history is scanned for rows written since the start that contain a case question, or a memory episode of token `eval` (`runner.pollution`); hits are printed and the exit code is 2.

### 162.4 Pre-answer verification of numbers and quotes (`assist/verify.py`)

- Only for a **typed** answer, after tools ran in the turn, that states numbers (two digits or more, citation markers aside) or quotes. One extra call, **no tools**, `max_tokens` 260, the default model (`VERIFY_MODEL`), a fixed system prompt (cached prefix): the draft, the question and **only the excerpts of the turn's tool results around each number/quote of the draft** (±160 characters, merged, at most `VERIFY_SOURCE_CHARS` = 5000), plus the list of the draft's numbers found nowhere in them. It asks for contradictions only — a number neither in the sources nor computable, arithmetic that does not add up, a value under the wrong label (TAEG as the nominal rate, gross as net, monthly as total), a quote not in the sources — and returns `{"ok": true}` or up to three issues in Italian.
- Issues become a short note **after** the answer («**Verifica automatica** — controlla questi punti: …»), streamed as one more delta: the answer itself is never held back. Timeout `VERIFY_TIMEOUT_S` (12 s); any failure leaves the answer as it is. `timings.verify` keeps ms, tokens and the outcome.
- `VERIFY_ANSWERS`: `0` (default), `1`, `shadow` (run and record, never change the answer); a turn's channel may override it (`--verify`).

**Measured on this host** (qwen38-27b via `eri-nothink`, 2026-11-05, the owner's 28-case set): it triggered on 19 answers; added latency **p50 1.8–2.6 s, p95 4.6–5.4 s** (one in-turn shadow run and two `verify-bench` passes), input 1.2k–7.8k characters. On mutated answers (one sourced number changed in a significant digit) it caught **17/19 and 18/18**. On the real answers it flagged 6 of 25: 1 real error and **5 false alarms on correct answers** — rounding (13.1 °C written as 13), a stale memory in the sources contradicting the document, an amount the OCR writes in cents (so its excerpt is not found), and «corrections» that are themselves wrong. Latency is within the owner's limit (p50 ≤ 3–4 s, p95 ≤ 8 s), precision is not: a wrong correction under a right answer is worse than none. **Shipped off** (`VERIFY_ANSWERS=0`); `shadow` and `verify-bench` measure it again after a prompt or model change; `1` turns it on.

### 162.5 Baseline (2026-11-05)

The owner's starter set (28 cases written from real conversations, expected values checked by hand on the source documents; on the server only), thinking on / level high, verification shadow: **23/28**.

| category | pass |
|---|---|
| routing (weather, home, timer, route, offline encyclopedia, news) | 7/7 |
| server diagnosis (all through `consult_agent`, 37–67 s) | 4/4 |
| agent routing | 2/2 |
| arithmetic | 2/2 |
| clarifying question | 1/1 |
| personal documents (financial documents, Paperless counts) | 7/12 |

Latency p50 49.7 s, p95 557 s; 2.49 M prompt / 73 k completion tokens; ~70 minutes for the whole set. The five failures are all numbers read from personal documents: an off-by-one row of a table, a fee reported under another fee's name, a total computed on a wrong duration, a dated item one month off, an OCR'd table misread. Three of them come from **wrong facts already distilled into the Brain's memories** by earlier conversations: the prefetch puts them in the prompt and the model trusts them over the document. The slowest turns are document questions: 2–11 minutes and up to 513 k prompt tokens over 22 steps, mostly re-reading before extracting.

### 162.6 Context hygiene — measured, nothing changed

| what | measured |
|---|---|
| system prompt | app 2 768 tokens, chat 2 859, assist (voice) 2 623 |
| tool schemas | app/chat 50 tools = **11 516 tokens**; assist 45 = 9 741. Largest: `estrai_da_documenti` 3.0k chars, `artifact` 3.0k, `elenca_documenti` 2.1k, `conta_documenti` 2.1k (the three document tools repeat the same filter block), `nearby_places` 1.7k, `github_repo` 1.6k |
| fixed first prompt of a fresh turn | 14.6–15.2k tokens: tools are ~78% of it |
| memory prefetch | 7 of 28 questions (the personal ones); 293–474 tokens; scores 0.39–0.81, the lowest are old conversation summaries |
| conversation history (21 days, 46 conversations) | last prompt p50 13 957, p95 33 115, max 44 773 tokens; turns per conversation p50 1, max 16 |
| ERI turns over 60k / 87k tokens | **0 / 0** in 21 days |
| condensation | 0 in 21 days |
| prompt cache (eval, 133 LLM steps) | 90.9% of prompt tokens cached, median step 97%; 7 steps under 20% |
| the whole llama-server (every consumer, ERI Code included) | 23.5k requests: prompt p50 1.7k, p95 41.5k, max 117k; 783 over 60k and 302 over 87k (none from ERI chat); prompts ≥ 8k reuse 75% of their tokens on average, 20% of them less than 20% |

What would be trimmed, in order (not done): (1) the agentic loop of document questions, not the history, fills the context — 10–22 steps re-reading the same documents; (2) the shared filter schema of the three document tools (~5k characters) and `artifact`'s description; (3) prefetch memories under ~0.5 score; (4) distilled memories that contradict their source document (memory hygiene, 162.5). History and condensation need nothing today.

**Tests.** `brain-assist/tests/test_eval.py` (number notations, every check kind, set validation, totals and compare, the example fixture; policy for built-ins, MCP `readOnlyHint` and patterns; an eval turn with `remember` + `home_control` records no conversation and no episode and reaches neither mem0's write API nor Home Assistant; the runner saves a run and finds no pollution, and the scan does find a recorded question; verification trigger, bounded excerpts, parsing, the note after the streamed answer, shadow, off = no extra call, no check without tools; the in-process extraction queues no job).

