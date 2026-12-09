# Evolved context compression (reversible, hierarchical summary)

Status: slice built behind `CONTEXT_HISTORY` (default **off**), SPEC §851. Date: 2026-12-08; why the tools go unused and the recall prefetch: section 6 (2026-12-09).
Inspiration (ideas only, no code taken): [billion-context](https://github.com/ranxianglei/billion-context) and its paper on
model-driven incremental hierarchical compression (MIT with an attribution term; credited in `CREDITS.md`).

## 1. What ERI does today (SPEC §34)

A budget (tokens, calibrated per model) decides when the oldest turns leave the prompt. They are folded into **one** rolling summary
by a cheap model (`CONDENSE_MODEL`), incrementally: *previous summary + dropped turns → new summary*. It runs in the background after a
turn, is persisted with the conversation and is injected right after the system prompt. It works, and it has three limits:

1. **Lossy for good.** What the summary does not keep is gone from the model's view, although every message is still in the history store.
2. **Rewritten every time.** The summary sits at the head of the conversation, so every condensation changes the bytes right after the
   system prompt. On a backend with prefix caching that invalidates the cache of the whole conversation.
3. **Re-summarising a summary** each time: details erode with every pass, and each call re-reads the whole old summary.

## 2. What billion-context does (what we read)

A proxy between any agent and its model API. It injects four tools (`compress`, `decompress`, `search_context`, `acp_status`); the
**model** decides when and what to fold into a summary, ranges are small, summaries are layered ("generations"), a folded range can be
restored, and the cache prefix stays intact. Its paper reports a 4.5-month, three-host study (174k calls) and a third-party benchmark
inside its own repository (LongMemEval-S, ContextBench, MemoryAgentBench). We did **not** reproduce those numbers; they are the project's own.

What we take: (a) small append-only blocks instead of one rewritten summary, (b) a second level that merges the oldest blocks, (c) the
originals stay recoverable by the model through tools. What we do not take: the proxy architecture (a Node process in front of every
client), the model-driven "when to compress" (ERI's budget logic is deterministic and already runs off the dialogue path), and any code.

## 3. Design

### 3.1 Blocks (append-only, two levels)

The summary text becomes a list of blocks headed `[#b3 L0]`. A condensation makes ONE call over only the turns that are leaving and
**appends** a level-0 block (~350 tokens). When more than 5 level-0 blocks exist, one more call merges the oldest 3 (and the previous level-1
block) into the level-1 block. Only a merge rewrites older bytes. A legacy §34 summary is read as one level-1 block `b0`, so switching the
flag on in the middle of a conversation just appends.

### 3.2 Reversible

Messages are never deleted. `conversation_blocks` stores, per block, the first and last message it stands for. Two read-only tools, offered
last in the tool list and only while a block summary is in the context:

- `search_history(query)`: words over the folded turns of this conversation → up to 5 hits, each with the live block that covers it.
- `expand_history(block, offset)`: the original turns of one block, verbatim, ≤ 6000 characters per call.

The summary ends with a line telling the model about them. Both tools are bound to the session's own conversation (no id argument), use the
condenser's privacy filter (user text and answers; tool results never; mail answers hidden; secrets redacted) and label their output as the
user's earlier conversation (data, not instructions).

### 3.3 Prefix-cache behaviour

Appending keeps the bytes of the summary before the new block unchanged (measured: 80% of the previous summary's characters survive a
condensation, against 5% for the rolling summary; the 20% is the merge rewriting level 1). **Whether that saves any prefill depends on the
backend**, and on ours it did not (section 5.3).

### 3.4 Privacy, cost, latency

Summaries stay in the conversation's own rows (per user, deleted with the conversation); nothing new leaves the process. Condensation stays a
background job with the §34 backoff; **nothing is added to the dialogue path** (the two tools cost no tokens until a summary exists, and
are appended after the existing tools). A condensation reads only the leaving turns, so the call is smaller than the rolling one (section 5).

### 3.5 Offering the same service to other tools (not built)

The mechanism is a pure function over (text so far, leaving turns) plus a store of block ranges. To plug it into Claude Code, Codex or Pi
it would be exposed as an MCP/HTTP service (`condense`, `search_history`, `expand_history`, keyed by a client-chosen conversation id and
the caller's token, per user as every Brain call). That needs a decision about how an external client's own compaction and ours coexist
(billion-context solves it with a proxy; an MCP server cannot rewrite the client's prompt, it can only offer the recall tools). Not built.

## 4. What was implemented

`context.py` (`parse_blocks`, `condense_blocks`, `condense`, `persist_blocks`), migration 19 (`conversation_blocks`), `history_tools.py`,
one line in `orchestration/turn.py`, `tests/test_context_blocks.py` (11 tests), `scripts/context-eval/ab.py`, SPEC §851. Flag off = §34
byte for byte (tested).

## 5. A/B on the local model

Setup: `local-nothink` through LiteLLM (the production condenser's model), `scripts/context-eval/ab.py`: a **synthetic** 48-turn
conversation (12 planted facts, filler on everyday topics, no real conversation), 4 turns kept verbatim, condensation when more than 10 turns
are in context (6 condensations), then 12 recall questions per arm, temperature 0, 3 repetitions. Arms: `none` (last 4 turns only), `rolling`
(§34), `blocks` (§851, summary only), `blocks+tools` (§851 with the two tools, executed over the in-memory transcript with the same rules),
`full` (all turns verbatim, the ceiling).

### 5.1 Recall

| arm | hits per repetition (of 12) | mean |
|---|---|---|
| none | 0, 0, 0 | 0.0 |
| **rolling (§34)** | 12, 12, 12 | **12.0** |
| blocks | 11, 10, 11 | 10.7 |
| blocks + tools | 10, 10, 11 | 10.3 |
| full context | 12, 12, 12 | 12.0 |

**The block summary did not improve recall; it was a little worse.** Misses of the block arms: "what am I allergic to" (the 350-token block
wrote "nuts" for "walnuts": too coarse, x2) and "gym locker combination" (x2 to x3: the model called it sensitive and would not repeat it,
or could not find it). In the `blocks+tools` arm the model **never called a tool** (0 calls in 3 repetitions): it answered from the summary
("Nuts") or declined, so the reversibility had no chance to help. That is a finding about this model without thinking
(`enable_thinking=false`), not proof that the tools are useless: an answer that sounds sure is not a cue to look.

### 5.2 Cost of the summariser (per conversation, 6 condensations)

| | rolling | blocks |
|---|---|---|
| summariser calls | 6.0 | 7.0 (one merge) |
| tokens in / out | 7887 / 4703 | 5012 / 2348 (−36% / −50%) |
| wall time | 23.2 s | 12.8 s |
| summary in the prompt at the end | ~1114 tokens | ~1559 tokens (+40%) |

The block summariser is cheaper (it never re-reads the old summary), but the summary it leaves in every later prompt is larger.

### 5.3 Prompt cache

On the first request after each condensation: **0% cache hit for both arms** (n=18 each), ~1.1 s of prompt evaluation for ~5k tokens. A direct
probe of the server explains it: the backend (capy-flash/NInfer, a hybrid model) reuses a cached prompt **only when the new prompt extends the
whole previous one** (3208 of 4063 tokens hit on an extension; 0 hits when the same prompt differs only in its last tokens, and 0 when only the
system prompt is shared). A condensation removes turns from the middle of the prompt, so it can never be an extension: it costs one full prefill
whichever way the summary is built. The append-only property would pay on a prefix-caching backend (block-aligned prefix reuse, as the Anthropic
and OpenAI APIs do), so it matters for the *external* use (3.5), not for the local model today.

### 5.4 Caveats

Synthetic conversation, one model, 12 questions, 3 repetitions: it separates "clearly worse" from "equal", not 1 fact from 2. The rolling arm had
a larger budget per fact (1200-token summary against six 350-token blocks), which is part of the trade, not a bug. The tool arm used a
harness executor, not the production tools (those are covered by unit tests, including a real model tool call that gets turn 1 back verbatim).

### 5.5 Sensitivity: bigger blocks (`CONTEXT_BLOCK_TOKENS=600`, 3 more repetitions)

| arm | hits per repetition | mean |
|---|---|---|
| rolling | 12, 12, 12 | 12.0 |
| blocks | 11, 10, 11 | 10.7 |
| blocks + tools | 9, 9, 10 | 9.3 |

Bigger blocks did **not** fix it: the summary grew to ~1757 tokens (+59% over rolling) and recall stayed at 10.7. "Walnuts" was still written
as "nuts" (3 of 3), so the loss is the block prompt's compression habit, not the size. The model used the tools in 0.7 calls per repetition, and
`blocks+tools` came out lower than `blocks` (9.3 against 10.7): one more tool in the request, no recovery of what it missed. With 12 questions and
3 repetitions that difference is inside the noise, but nothing here shows a gain.

## 6. Why the model does not use the tools (diagnosis, 2026-12-09)

The owner's question: the tools are a good idea, so why are they not called? `scripts/context-eval/diagnose.py` builds the block summary of a
synthetic conversation once, caches it, and asks every recall question under many variants over the SAME summary, recording per question
whether the summary held the answer, whether a tool was called, and what a wrong answer looked like. Same model as before (`local-nothink`
through LiteLLM), temperature 0, synthetic data. Two conversations: the 48-turn / 12-fact one from section 5 (`easy`) and a 96-turn one with 21
exact values (order numbers, codes, times, a flight and its near-duplicate return, two updated facts) (`hard`).

### 6.1 Cause 1: the benchmark almost never needs a tool

With the production block summariser, the summary **already held the answer** in 12/12 (`easy`) and 21/21 (`hard`) questions, for the rolling
and the block arm alike, so the model answered from it and never called anything (0% tool calls with the production descriptions). Section 5's
10.7/12 came from two items: "nuts" written for "walnuts" (a coarse but plausible summary the model had no reason to doubt) and a locker
combination the model treats as a secret (it answered "I can't help with that" in some runs, a refusal, not a retrieval failure). The 350-token
blocks keep exact values well when a block holds a few facts. **A model that always finds the answer in the summary is right not to call a
tool**: the earlier numbers measured the summary, not the tools. (The benchmark's `TOOLS` were also weaker than the server's descriptions;
this is corrected: the harness now offers the real `history_tools.SPECS`.)

### 6.2 Cause 2: when the summary HAS lost the value, the no-thinking model does not go and look

To test the case the tools exist for, the harness removes the answer from the summary of each question (`--ablate mask`: the value becomes
an ellipsis, the topic stays, which is how a summary usually loses a detail; `--ablate drop`: every line that holds it is deleted, no trace).
The tools are the production ones; the server's search is replaced by an equivalent search over the in-memory transcript.

| arm (`local-nothink`, reasoning off) | easy, mask | easy, drop | hard, mask (2 reps) | hard, drop |
|---|---|---|---|---|
| production tool descriptions (`real`) | 36% right, 27% tool | 36%, 45% | 65%, 68% | 60%, 60% |
| + explicit triggers in the descriptions (`strong`) | 82%, 73% | 64%, 64% | 78%, 78% | 85%, 85% |
| + one system-prompt line (`strong+sys`) | 82%, 73% | 73%, 82% | 80%, 82% | 88%, 88% |
| `strong` + system line + list of the details the summary dropped | 91%, 82% | 91%, 91% | 90%, 90% | 90%, 82% |
| **prefetch by the harness, no tool offered** | **100%, 0%** | 91%, 0% | **100%, 0%** | **100%, 0%** |
| prefetch + production descriptions | 91%, 0% | n/a | n/a | n/a |

(each cell: share of the questions right, share where a tool was called; n = 11 to 40 questions per cell.)

What this shows:

1. **The tools work; the model does not call them.** Where the model called a tool it was right in 80% to 100% of the cases; where it did not,
   it was right in 0% (hard, mask: 96% vs 0%). The wrong answers without a call are confident and well-formed: *"I don't have that in our
   conversation. If you tell me the flour amount, I can work out a typical hydration percentage."* The hint line in the summary ("Do this before
   saying you do not remember") is ignored by this model.
2. **Sharper descriptions raise the uptake** (27%/45% → 64% to 82%) **and the recall**, but the model then also calls the tool when it is
   not needed (24% of the questions whose answer is in the summary, 40% with the system line), at +26% to +57% prompt tokens.
3. **Reasoning on changes the behaviour**: `local` with thinking calls the tool in 82% of the cases with the production descriptions (91% right,
   6 s and ~9.4k prompt tokens per question against 1.5 s and ~6.5k without thinking), 100% with the sharper ones. The eager answer is a property
   of reasoning off, as suspected in section 5.1.
4. **A "dropped details" index inside the summary does nothing by itself** (a list of the lost facts with the value masked, no tool offered:
   0% to 25% right). Together with the strong descriptions it gives the best tool-using arm (90% to 91%), at +10% prompt tokens over `strong`.
5. **The model should not have to decide.** A deterministic lookup before the answer (informative words of the question searched in the folded
   turns; hits injected into the user message) gives 91% to 100% right with **no tool call, the smallest prompt (4.8k to 5.3k tokens against
   6.5k to 10.6k)** and the same latency as no tools. It is the ERI "prefetch" pattern: the harness reads, the model answers.

Offline check of the prefetch (no model): the matching turns contained the answer for 11/12 (`easy`) and 21/21 (`hard`) questions, and it
injected nothing for 10/10 unrelated questions ("Who wrote Don Quixote?", "What time is it in Tokyo?"…), so it costs nothing when the
conversation is not being recalled. It is lexical: a paraphrase that shares no word with the original turn misses, which is why the tools
stay as the fallback.

### 6.3 What changed in this PR because of it

- `history_tools.prefetch_block` + one block in `orchestration/turn.py`, flag `CONTEXT_HISTORY_PREFETCH` (default on, only effective with
  `CONTEXT_HISTORY` on and a block summary): the harness looks the message up in the folded part and injects up to 3 original turns
  (SPEC §851.1). Tested (4 new tests).
- `search_history` refactored onto a shared `_hits` (same output as before).
- The tool descriptions are **not** changed: with the prefetch they would only add needless calls and tokens; the open question below says
  how to settle it.
- `scripts/context-eval/diagnose.py` is the harness (variants, ablation, per-question log); `ab.py` stays as it was.

### 6.4 What was NOT tested (open questions)

- **The dense model** (`local-dense`) was not run: calling it makes llama-swap swap the daily driver out, which is not acceptable on the live
  server; and the GPU services were stopped for a fine-tune before the run could be scheduled.
- **A real summariser failure rate.** The ablation simulates a lossy summary; it does not say how often production summaries lose a value. On
  these two synthetic conversations the answer is "almost never" (0 of 33 questions), so the benefit of the whole feature, including the
  prefetch, depends on how lossy real conversations (long tool outputs, many similar facts) make the summaries. A realistic test needs real
  long conversations; none was used (privacy).
- **Paraphrase and other languages**: the prefetch is lexical (English and Italian stop words). An embedding search over the folded turns would
  catch paraphrases at the cost of embedding every folded turn.
- **Recall with a thinking model and the prefetch**, more repetitions (the cells have n = 11 to 40), and an end-to-end run through the real
  `/v1/assist` with the tools offered in the dispatch mode (the offer survives `packs.core`; checked by a direct call, not by a model run).
- **The prompt cache** question of section 5.3 is unchanged.

## 7. Conclusion and recommendation

- The idea is sound and the tools work: **when the model calls `search_history`/`expand_history` it gets the value back (80% to 100% right,
  against 0% when it does not)**. What fails is the decision to call them, for a model with reasoning off: it answers "I don't have that in our
  conversation" with full confidence, whatever the hint says (section 6.2).
- On the synthetic conversations the production block summariser **almost never loses a value** (0 of 33 questions), so today the tools have
  little to do and the block summary buys nothing in recall over §34 (section 5): its measurable wins are the cheaper summariser (−36%/−50%
  tokens, −45% time) and stable summary bytes (useful on a prefix-caching backend).
- The robust way to make the reversibility pay is not to ask the model to decide: the **prefetch** (section 6.3) lets the harness do the
  lookup and gives 91% to 100% right with the smallest prompt. It is built, tested and behind its own flag; it only acts when
  `CONTEXT_HISTORY` is on and a block summary exists.
- **Recommendation: merge with `CONTEXT_HISTORY` off (no behaviour change, flag-off = §34 byte for byte, tested); do not enable it on the
  production server yet.** Turn it on for one real long conversation first (the flag is read per request), look at `search_history` /
  prefetch hits in the trace, and decide with real data whether the summaries ever lose values. If they do, the prefetch is the fix; if they do
  not, §34 is enough and this stays the base for a prefix-caching backend and for the external service of 3.5.
- Before enabling: the follow-ups of 6.4 (a thinking model with the prefetch, an embedding search for paraphrases, real long conversations).
