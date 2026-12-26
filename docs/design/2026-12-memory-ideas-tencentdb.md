# Memory ideas from TencentDB Agent Memory: four points, checked against what ERI already has

Status: investigation and design, 2026-12-13. **Nothing here changes behaviour.** The one new SPEC section is
[§927](../brain-assist/spec/0927-tool-output-archive-by-id.md) (point 1, design only). Code facts were read on `origin/main`
(74fa69840) on the same day. Design inspired by the project below; **no code was copied or read beyond its README**.

## Riepilogo in italiano

- **Fonte.** TencentDB Agent Memory (MIT, plugin per OpenClaw/Hermes, SQLite+sqlite-vec). Letto solo il README. I numeri di beneficio
  (WideSearch 33→50 %, PersonaMem 48→76 %, fino a −61 % di token) sono **dichiarati dagli autori**, non riprodotti.
- **1. Archivio degli output degli strumenti per ID: FARE** (a fasi, prima contatori in `shadow`). È l'unica idea che aggiunge qualcosa di
  reale: oggi dentro un turno i risultati restano interi (tetto 6000 caratteri ciascuno) finché il server non rifiuta un passo (§142).
  Soglia **non** a percentuale: `min(frazione della finestra, tetto assoluto per modello)`, perché la caduta di qualità è a ~87k su una finestra
  da 262k. SPEC §927.
- **2. Profilo persona (L3): FARE DOPO, solo il delta.** Esiste già: `scripts/hierarchy.py` + `brain.persona()` + `prompt.persona_text` (settimanale,
  cache 6 h, in coda al prompt di sistema). Mancano: provenienza **per riga**, correzione da parte della persona che congela la rigenerazione,
  trigger a conteggio. In più un difetto vero: se mem0-api non risponde, la persona **vuota** resta in cache 6 ore (piccola correzione, PR a parte).
- **3. Benchmark pubblico: FARE DOPO** (quando old PR 1106 in shadow ha dati). PersonaMem v1 (MIT, scelta multipla, senza giudice) + un sottoinsieme
  stratificato di LongMemEval (MIT, ma il giudice ufficiale è GPT-4o: va sostituito). LoCoMo è CC BY-NC. Tutto in inglese: l'italiano resta a §265/§729.
  Circa 10 ore-GPU di notte per due backend su ~50 domande (stima).
- **4. Cadenza e fail-open: NON FARE come proposto; FARE DOPO un contatore.** Il prefetch è già fail-open con 0,8 s (Tencent: 5 s). Restano 3 buchi
  piccoli (persona fino a 15 s a freddo, attese senza timeout visibile, vuoto in cache). La cadenza «ogni N conversazioni» serve solo alle conversazioni
  lunghe che non vanno mai a riposo: oggi l'estrazione legge **solo la coda** di 12000 caratteri. Prima si conta quante sono.
- **Ordine:** (a) correzione cache persona vuota + contatori (4 e 1-shadow); (b) §927 fase 2; (c) benchmark; (d) delta del profilo; (e) cadenza se il contatore lo giustifica.

## 0. What the Tencent project is (README only)

| Piece | What it says |
|---|---|
| Layers | L0 raw conversation, L1 atomic facts, L2 scene blocks (Markdown), L3 `persona.md`; drill-down persona → scenario → atom → conversation |
| Short-term offloading | raw tool outputs archived in `refs/*.md`, per-step summaries as JSONL, a compact Mermaid canvas on top; the agent reads a `node_id` back to verify a detail; mild compression at 50 % of the window, aggressive at 85 %, canvas budget 20 % (off by default, needs a patch of the host runtime) |
| Cadence | L1 extraction every 5 conversations (warm-up 1, 2, 4…), also after 600 s idle, at most 20 memories per pass; scene passes ≥ 900 s apart; persona every 50 new memories |
| Recall | keyword / embedding / hybrid (RRF), 5 results, **5000 ms timeout; on timeout the injection is skipped** and the turn goes on |
| Reported numbers | WideSearch 33 → 50 %, SWE-bench 58.4 → 64.2 %, AA-LCR 44.0 → 47.5 %, PersonaMem 48 → 76 %, tokens down 31-61 % (the authors', on their host, not reproduced here) |
| Licence, backend | MIT; Node ≥ 22.16, SQLite + sqlite-vec by default, Tencent Cloud Vector DB as an option |

What we are NOT told (README only): the size of the prompts, how often the offload fires, the cost of the re-prefill, any ablation of the canvas vs the
archive, any non-English result. Treat the numbers as «the idea can work», not as a forecast for a local 3B-active model.

## 1. Tool-output archive by id (short-term context offloading)

### 1.1 What ERI does today

Code references are in [§927.1](../brain-assist/spec/0927-tool-output-archive-by-id.md). In short:

- **Inside a turn nothing reduces tool results.** Each is capped to 6000 characters (`untrusted.cap`, §39) and stays in `st.messages` for every following step. The only
  in-turn reduction is reactive: after the server refuses a step as larger than its context, `budget.shrink_turn` cuts this turn's results to 2000 characters, once (§142).
- **Between turns** `_compact_turn` keeps 300 characters per result (800 for search tools, 2400 per turn); the condensers (§34, §851) never read tool results, by design (privacy).
- **Sub-turns.** A consult (§117) runs its own loop (6 steps, 12 in background; per-agent limits §264.8) and hands back only its answer (`CONSULT_RESULT_CHARS` 4000, relay 12000). A
  long-job subtask (§109) is one 20-step turn. Deep Search has its own pipeline.
- **Ledgers that exist.** `piano_lavoro` keeps a checklist of subtasks and their condensed results; the session board (§779) is a card list the person edits in ERI Code. Neither holds raw tool output,
  and they are not meant to.
- The local-model evidence we already have (`2026-11-15-local-dag-planning.md` §7, 126 scored runs): the plain loop 90 %, clean per-node micro-contexts 74 % **with 340 repeated tool calls against 4**.
  A design that hides earlier results from the model has a known failure: the model asks again.

### 1.2 What the idea adds, honestly

- **Real:** a turn with many calls would carry a smaller prompt for the later steps, which on a local model is both quality (the cliff) and speed (decode at long context is slower).
- **Not proven for us:** that the 87k the owner saw is made of tool results. The arithmetic does not close by itself: 20 results × 6000 characters ≈ 34k tokens at the estimator's 3.5
  characters per token. The rest has to be the system prompt and tool schemas, the history, a consult relay (12000 characters), per-tool limit overrides (`TOOL_OUTPUT_MAX_CHARS_OVERRIDES`), images, or reasoning text.
  And 20 calls exceed `CONSULT_MAX_STEPS` (6), so they were parallel calls, a background consult, or a per-agent limit. **Phase 0 is to measure, not to build** (§1.4).
- **Not copied:** the Mermaid canvas (a second structure the model must keep consistent; our evidence is against harness structure around the loop), the 50 % «mild» pass (every rewrite of an earlier
  message re-prefills everything after it on a llama.cpp backend: the KV cache is a prefix), the percentage-only trigger (on a 262k window 50 % is 131k, after the cliff).
- **Cost we add:** one re-prefill per offload batch, a tool block that changes (one more tool, last, only after an offload), a new way for the model to be wrong (it reads a stub as if it were the data). All three are things the measurement must show are smaller than the gain.

### 1.3 How to integrate (small PRs, flag, rollback)

SPEC §927. In three PRs: (1) `TOOL_ARCHIVE=shadow`: counters only, no prompt change; (2) the archive, the stub, `read_tool_result`, the history rewrite; (3) optional summary line / ledger / persistence, only if asked by the data.
Rollback is the variable. Phase 1 stores nothing outside the turn's memory, so there is no erase path to add and no new place where raw tool results live at rest.

### 1.4 How to measure

1. **Where the tokens are** (before any code): for the long turns in the trace, plot `usage.prompt_tokens` per step against the sum of tool-result characters; the shadow counter of PR 1 does this for every turn and
   writes counts only (steps, estimate, chars in tool results, chars that would be archived). Decision input: the share of the prompt that tool results are at the step where quality drops.
2. **Replay set:** 20-30 invented long tool turns (a finance-style consult with 15-20 lookups, a research turn, a mail triage), canned tool results, the `scripts/eval/` harness and its loop guard (SPEC §790) plus the in-ERI eval (§162).
   Arms: flag off, on with the percentage trigger only, on with the absolute trigger. Seeds repeated (`--repeat`).
3. **Metrics, primary first:** repeated identical tool calls; `read_tool_result` calls per archived result; task success by mechanical oracle (state-based, like the DAG benchmark); wall time and prefill time per turn; prompt tokens at the last step.
4. **Ship rule written in advance** (§927.6): default-on only if success ≥ +10 points on turns that cross the trigger, nothing different below it, repeated calls ≤ 2× the plain loop, ≤ 15 % more wall time. Otherwise it stays an opt-in setting.

**Estimated benefit:** unknown until step 1. A guess to be corrected by the data: if tool results are over half of the prompt at the cliff, a fair gain on 15-20-call turns; if they are a quarter, the cheaper fix is to lower `TOOL_OUTPUT_MAX_CHARS` for the tools involved (zero code) and not to build this.

### 1.5 Risks

Privacy: new copy of raw results? No, phase 1 reuses the object that already holds them and drops it with the turn (§927.4); nothing to external services; nothing in logs, trace, push, live bus. Token: the stub is small; the tool schema adds ~100 tokens only after an offload.
Latency: re-prefill per batch (measured, §1.4). Local models: they may not call the tool when they should (the `search_history` prefetch in §851 measured about 3 calls in 10 when the model must decide: the same trap; mitigated by the stub's explicit instruction, not solved).

### 1.6 Cost and verdict

Phase 1 counters: about one day. Archive and tool: two to three days with tests. GPU: one evening for the replay.
**Verdict: FARE**, starting with the counters; the archive itself (PR 2) goes ahead only if step 1 shows tool results are a large share of the prompt at the cliff.

## 2. A generated «persona profile» layer (L3)

### 2.1 What ERI already has (so this is a delta, not a new layer)

| Tencent L3 property | ERI today |
|---|---|
| A profile file regenerated from lower layers | `scripts/hierarchy.py` (weekly host script): L2 «scenario» per (person, category) with ≥ 4 memories, and **one L3 «persona» per person** (tag `l3-persona`), upserted in place (§733, `POST /v1/memories/hierarchy`) |
| Traceable | `provenance.derived_from` = counts by kind, how many the person confirmed, the weakest kind, `source_ids` ≤ 50 (§166, §733). Per **summary**, not per line |
| Unconfirmed facts not laundered | unconfirmed document facts of the sensitive categories never enter a summary (§733, §731); facts have `valid_from` / supersession (`fact_key`) and the memory layer in old PR 1106 adds `valid_to` / `superseded_by` (referenced only) |
| Stable prefix for the prompt cache | **Already done.** `brain.persona()` caches 6 h so the text is identical across turns «because it sits in the system prompt (prefix cache)»; `prompt.persona_text` clips to `PERSONA_CHARS` (700) and the tail of the system prompt carries it last, so a change invalidates only the end of the cached prefix (§114) |
| Inspectable by the person | the dashboard Memorie tab shows L1/L2/L3 (`memorie.js`); the person can edit a memory like any other. A hand edit is overwritten by the next weekly run |
| Entity-level pages with `generated: false` freeze | designed in §807 M3 and `mem0api/entity_pages.py` (a page edited by a person is never regenerated) — not applied to the persona |

### 2.2 The real gaps

1. **Provenance per line.** The persona is a paragraph; the drill-down from a sentence to its memories is not stored. Add: each sentence generated with the ids of the memories it uses (the model returns
   `[sentence, ids]`, the harness checks every id was in the input and drops a line with none: «no evidence, no line», the rule `insights.py` already follows). Cost: one prompt change in `hierarchy.py` and a stored list.
2. **A correction by the person that sticks.** Reuse the §807 M3 rule: an edited or deleted line is marked `generated: false` / tombstoned and the next run keeps it and never regenerates it from the same evidence.
3. **Trigger by count.** Today weekly. Tencent regenerates every 50 new memories. **Trade-off to name:** each regeneration changes the system-prompt bytes and invalidates the cached prefix from the persona on (history included), on every
   chat of that person. A count trigger that fires often is worse for the cache than a weekly one. Recommendation: keep weekly plus «on demand when the person corrects a line»; do not add a count trigger.
4. **The 700-character clip** may be the real limit on usefulness. Unmeasured.

### 2.3 A defect found while reading (fix separately, not in this PR)

`brain.persona()` catches `ApiError` and then **stores the empty text for 6 hours** (`_PERSONA[user_id] = (now + 6 h, "")`). One slow or failed call to mem0-api at the wrong moment removes the persona from every turn of that person
for six hours, and the prompt bytes change (the tail is shorter), so the cache misses too. Fix: do not cache a failure (or cache it for 30-60 s). Test: a failing call then a succeeding one within a minute returns the text.
Also `persona_text` asks up to 3 users **one after the other** with a 5 s timeout each: worst case 15 s on a cold cache with mem0-api down (point 4).

### 2.4 How to measure

- **Is the persona used and useful?** Eval cases (§162 `--set memory`, §742 smoke) in two arms, persona on vs off in the prompt: questions where a stable preference changes the answer («suggest a restaurant», «write this mail»).
  Metric: mechanical `contains` / `not_contains` checks, no judge.
- **Is per-line provenance honest?** Offline: fraction of lines with ≥ 1 valid id, fraction whose ids support the line (spot check with the existing contradiction/provenance helpers), lines dropped.
- **Cache:** count persona changes per month per person (bytes of the system prompt) from the existing prompt-cache counters.

### 2.5 Verdict

**FARE DOPO** (after old PR 1106 and point 3 give a base to measure on), as three small PRs: line-level provenance, edit-freezes, drill-down in the dashboard. The empty-cache defect (§2.3) is a separate bug fix, to do now.
Benefit: trust and inspectability more than answer accuracy; say so, and do not promise a score.

## 3. A public personalization benchmark

### 3.1 The candidates (checked 2026-12-13)

| Benchmark | Format | Licence | Notes for us |
|---|---|---|---|
| **PersonaMem v1** (COLM 2025) | simulated user-LLM histories, up to 60 sessions, 15 task scenarios, 7 in-situ query types; **multiple choice** (`all_options`), contexts of 32k / 128k / 1M tokens | repo MIT; the Hugging Face dataset is tagged MIT | no judge needed; English (not stated). The 48 → 76 % Tencent quotes is its own run |
| PersonaMem v2 | 1000 personas, 20k+ preferences, 300+ scenarios | dataset card CC-BY-4.0 (an unofficial mirror has no licence) | larger; implicit personas |
| PersonaMem v3 | omni-platform, agentic tasks | **code MIT, data inherits CC-BY-NC-4.0** | not for a project that may become commercial: skip |
| **LongMemEval** | 500 questions, five abilities (extraction, multi-session, **knowledge update**, temporal, **abstention**); S ≈ 115k tokens (~40 sessions) per question, M ≈ 500 sessions | MIT | the official scorer is a **GPT-4o judge** — an external service, not acceptable for our rule; needs a local judge or string checks |
| LoCoMo | 10 long conversations (a subset of 50), QA and summaries | **CC BY-NC 4.0** (the `LICENSE.txt` of the repository) | internal use only; do not redistribute; categories/metric not verified here |

None of the three was run here. Languages: English, as far as the pages say (not stated for any of them): **Italian stays covered by our own corpora** (§265 retrieval, §729 distiller, the Italian cases in `scripts/eval/`).

### 3.2 What we have

- §265 / `mem0-api/tests/bench/`: 216 invented memories, 66 questions, recall@5, MRR, stale-value rates, leaks (offline, deterministic, no model).
- §729 `mem0-ingest/eval/`: 49 invented documents, a real model, per-fact precision/recall.
- §162 / §742 / §790: in-ERI turns (~280 cases) and the model-level A/B (58 cases). No LLM judge on purpose.
- old PR 1106 (open, referenced only): `MemoryStore`, own extraction with quote verification, `MEMORY_SHADOW=log` comparing it with the library, and `mem0-api/eval/memory_eval.py` (synthetic write path, scripted or `--live`).
  **Missing today:** an end-to-end «ingest conversations → ask a later question → was the right fact used» test that does not depend on our own corpus. That is what a public set would add: an outside reference, and a way to say «old PR 1106 is not worse than mem0» that is not graded on our homework.

### 3.3 Design

- Run the **same stratified subset under both `MEMORY_BACKEND` values** (`mem0` vs `pg+mem0-infer`/`pg`), same extraction model, same answering model, same retrieval budget. The difference is the result; the absolute score is not comparable with papers (a 3B-active local model, Italian-free, a different reader).
- Subset: ~50 LongMemEval questions weighted to **knowledge-update, temporal and abstention** (what supersession and `valid_to` are for), + a PersonaMem v1 slice of the 32k contexts. Data downloaded at run time into a git-ignored folder, **never committed** (licence, size).
- Scoring: PersonaMem v1 by option letter (mechanical). LongMemEval by a normalised string/number check where the reference answer is short, and a **local** judge (the batch model) for the rest, whose agreement is first checked on 30 answers read by the owner.
  No external service, nothing leaves the machine.
- Ingest as a script under `scripts/eval/` that talks to a **throwaway** mem0-api instance (the rehearsal compose of old PR 1106), never the real store.

### 3.4 Cost (an estimate, to be corrected by a pilot of 5 questions)

~50 questions × ~40 sessions × ~3k tokens ≈ 6M tokens to prefill and ~2000 extraction calls of a few hundred tokens each. At roughly 1k tokens/s prefill and ~50 tokens/s decode on the local driver that is of the order of **4-5 GPU-hours per backend**, ~10 for the pair, plus answering. An overnight job on a GPU slot that nothing else uses (the extraction competes with the interactive driver: schedule it, as `mem0-ingest` is).
Sessions shared between questions of LongMemEval should cut this; unknown until the pilot.

### 3.5 Verdict

**FARE DOPO**: when old PR 1106's shadow log has a week of real comparisons and the 5-question pilot has a cost. It answers a question nothing else answers (is the new layer worse than mem0 on an outside yardstick), but a green shadow log on our own data comes first.
Benefit: a number to put beside «no regression» before the backend flag is flipped; not a quality improvement by itself.

## 4. Extraction cadence and fail-open recall

### 4.1 Recall: already fail-open, tighter than Tencent's 5 s

- The Brain prefetch is `asyncio.wait_for(fast_lane(...), timeout=0.8)` (`orchestration/turn.py`); `asyncio.TimeoutError` and `ApiError` are caught, the block is simply not added and the turn goes on; the trace records `timings["prefetch_mem"] = {ok, ms, timeout, err}` (N12). `fast_lane` itself swallows a failed user search. `brain._req` turns an httpx timeout into `ApiError(504)`.
- The explicit `ask_brain` tool waits `tool_budget_s()` on a shielded task and falls back to the fast memory search (`brain_tools.py`).
- **Holes (small):** (a) `persona_text` — up to 3 users sequentially × 5 s on a cold cache, and a failure is cached empty for 6 h (§2.3); (b) the other prefetch awaits (`hist_task`, `know_task`, `notes_task`, `proj_task`) have **no timeout visible at the call site** — each may time out inside its own helper; this was not verified, check before deciding; (c) a non-`ApiError` exception from a prefetch helper would not be caught at that line.
- Fix, if the check confirms: one `_bounded(coro, seconds)` helper used for all prefetch blocks and the persona (each ≤ 1-2 s, in parallel, empty on failure), never cache a failure. Test: each helper made to hang, the turn still answers within the bound.
- **Verdict on the 5 s fail-open: NON FARE as a feature** (done, and stricter); **FARE as a small hardening PR**.

### 4.2 Extraction: what happens today

- **Trigger:** end of a conversation = idle `MEMORY_END_SESSION_IDLE_S` (default 1200 s; WhatsApp has its own) or an explicit end; the sweeper runs every 60 s, resumes after a restart, 3 attempts (`memory_end.py`). The public default of `MEMORY_END_SESSION_MODE` is `dry_run`; production setting is not a repository fact.
- **What it reads:** the last `MAX_TURNS` = 40 turns, each message clipped to 1200 characters, and the **tail** of the transcript up to `PROMPT_CHARS` = 12000 characters (~3k tokens). At most `max_facts` = 6 facts per episode, deduplicated against a search. No tool results, no images, no mail bodies, no health conversations (§727, §728).
- **What that means:** a conversation that never goes idle for 20 minutes (a long working chat, a voice session) is distilled once, at its end, from its **last ~12000 characters**: the head is never seen. A crash is covered (episodes are on disk). The cap of 6 facts is per episode, so an hours-long chat has the same ceiling as a five-minute one.
- Tencent's cadence (every 5 conversations, warm-up 1-2-4, 20 per pass, 600 s idle) is for an agent that has many short sessions. Ours is one episode per conversation, which is simpler and fine for short ones. The warm-up has no equivalent need.

### 4.3 What would be worth adding

A **chunked episode** for long conversations only: when an open episode has more than `MEMORY_END_CHUNK_CHARS` (say 12000) of new text since the last extraction, extract that chunk now (same rules, same dedup, the 6-fact cap per chunk), mark the cursor (`memory_episodes` already stores first/last `seq`).
No «every N conversations», no warm-up.
**Measure first (one counter, one PR):** the share of processed episodes whose transcript was clipped (`> PROMPT_CHARS` before the tail cut, or `> MAX_TURNS` turns), by channel, and the distribution of their length; counts only. If that share is under ~5 %, stop here.
If it is higher: A/B on the last N long conversations of the owner's own store, read read-only, comparing facts found with the tail vs with chunks, scored by the owner on a sample (precision) and by the number of duplicates; GPU cost is the same extraction call per chunk.

### 4.4 Verdict

Fail-open: **already done; FARE only the hardening** (§4.1). Cadence: **FARE DOPO the counter**; likely a small chunked-episode PR for long chats and nothing else.

## 5. Things from the Tencent repository that we do NOT need

- **Infinite retention without deletion.** Their layers keep everything forever and the README has no erase story. We have a person-level erase that sweeps every store (`erase.py`, GDPR art. 17), retention settings for chat history, soft-archive and supersession with a trail, and a privacy guard in CI. Any adopted layer must pass `tests/test_erase.py`; we take nothing that cannot be erased.
- **The OpenClaw and Hermes plugins and their runtime patch script.** Hermes is stopped and its provider code is only an optional integration; ERI's harness is brain-assist. We do not carry a plugin for someone else's host.
- **The Tencent Cloud Vector Database backend, remote embedding services, a second store.** Our store is PostgreSQL/pgvector; a second store (SQLite + sqlite-vec, Node 22) would be a second place for personal data, with its own backup, erase and leak paths.
- **The Mermaid canvas** for local models (§1.2), and the gateway API key/CORS add-ons (we have the broker and bearer model).
- **L0 «all raw dialogue» as a memory layer.** Our conversation history is that, with its own retention; memory is not a transcript store.
- **Regeneration with no human gate.** Their persona is rewritten every 50 memories with no «unconfirmed» state; ours stops unconfirmed facts at the door (§731).
- **Their benchmark numbers** as a target: a different host, a different model class, English; not reproduced.

## 6. Priority order

1. **Hardening and counters, no behaviour change (days):** (a) do not cache an empty persona on failure, bound the prefetch awaits (§2.3, §4.1); (b) `TOOL_ARCHIVE=shadow` counters (§927 phase 1); (c) the clipped-episode counter in `memory_end` (§4.3). They are cheap, they decide the rest.
2. **Point 1 phase 2** (§927) if the shadow counters and the trace show tool results dominate the prompt at the cliff. Highest value-to-risk: it is the only idea that addresses an observed failure.
3. **Point 3** (public benchmark pilot) once old PR 1106 has shadow data; it unblocks the decision on the memory backend.
4. **Point 2 deltas** (per-line provenance, edits that stick); trust, not accuracy.
5. **Point 4 chunked episodes** only if the counter says long chats are common.

## 7. Decisions for the owner

1. Go ahead with step 1 (the persona-cache fix, prefetch bounds and the two counters) as separate small PRs?
2. Is an overnight GPU slot of ~10 hours acceptable for the benchmark pilot, and may English public datasets (MIT) be downloaded to the server, not committed?
3. Do you want a SPEC for points 2-4 now, or after the counters have numbers (recommended)?

## Sources

- TencentDB Agent Memory README: <https://github.com/Tencent/TencentDB-Agent-Memory> (MIT; read 2026-12-13, README only).
- PersonaMem v1: <https://github.com/bowen-upenn/PersonaMem> (MIT; dataset <https://huggingface.co/datasets/bowen-upenn/PersonaMem-v1>); v2 <https://github.com/bowen-upenn/PersonaMem-v2> (dataset card CC-BY-4.0); v3 <https://github.com/bowen-upenn/PersonaMem-v3> (data CC-BY-NC-4.0, inherited).
- LongMemEval: <https://github.com/xiaowu0162/LongMemEval> (MIT; GPT-4o judge in the official scorer). LoCoMo: <https://github.com/snap-research/locomo> (`LICENSE.txt` = CC BY-NC 4.0).
- Licence statements for PersonaMem and LongMemEval come from the repository pages and a web search of 2026-12-13, not from the licence files themselves: re-read the files before downloading.
