## 696. Thinking budget for the local model (2026-11-27, branch `feat/thinking-budget`)

The local model (`qwen38-27b`, llama-swap / beellama.cpp, Qwen3.8 template) sometimes
reasons far too long (audit of 2026-11-27, items 1 and 5: steps of 4000-8400 tokens, 75-200 s).
The fix in old PR 751 repeats the step with thinking off, which changes byte 0 of the prompt for the
`high`/`low` levels and forces a full prefill. This section adds a **thinking budget**: the reasoning
is closed after N tokens and the model goes on to the answer **in the same request**.

Not done on purpose: the idea of cutting the stream on the client and continuing the generation
with a closing sentence (measured below: it does not keep the KV of the partial reasoning, and can
lose the whole prompt); changing the reasoning level, the template or the model; any change for an
API (paid) model, for a non-streamed channel, or for a turn without reasoning.

### 696.1 Contract

- Flag `THINKING_BUDGET_TOKENS` (settings `thinking_budget_tokens`), **default 0 = off**: the request is
  byte for byte the one it was.
- On: a **streamed** step of a **local** model whose thinking is on (`llm._local_thinking`) sends the extra
  body field `thinking_budget_tokens: N` (`llm._payload`, `llm.chat_stream`). llama.cpp closes the
  reasoning by itself at N tokens and writes the answer or the tool call in the same generation: same
  slot, same KV, prompt untouched, `chat_template_kwargs` untouched (the reasoning level and the
  prefix of later turns do not change).
- N is capped by `llm.think_budget_for`: `min(flag, max_tokens - 1024)`, and no budget at all under 256.
  Without the cap the flag would do nothing: a thinking step gets `max_tokens` 4000
  (`_max_tokens`), and the answer comes out of the same room, so the budget must sit below it.
- Trace: the final stream event carries `thinking_budget` (reasoning chunks counted, about one token
  each) when the reasoning reached the budget; `loop.py` puts it in `timings.llm[i].thinking_budget`
  and in `timings.thinking_budget` (the first step that was cut), and `meta.trace.limits.thinking_budget`
  shows it (`feedback/trace.py`).
- Untouched: non-streamed `chat()`, API models (`_is_cloud`), turns with thinking off, the length
  guard of B1/B1 bis and of old PR 751 (a step that still ends by `length` goes through it as before).
  This branch does not touch the code of old PR 751 and does not need a rebase on it (different regions
  of `loop.py`).
- The server already runs `--reasoning-budget 8192` (llama-swap command line of `qwen38-27b`), which
  is above the `max_tokens` of every step: it never fires in practice. The per-request field overrides it.

### 696.2 What was measured (2026-11-27, against llama-swap :9292, model `qwen38-27b`, one prompt of about 4000 tokens, `reasoning_effort: high`)

**(a) Which form of continuation works.** A last `assistant` message whose `content` is
`<think>\n` + partial reasoning + closing sentence + `\n</think>\n\n` is **prefilled** by the server: the
model goes on with the answer (or the tool call: tested with a `get_weather` tool, the call is correct).
It works with and without `continue_final_message: true` + `add_generation_prompt: false`. A
non-streamed answer **echoes** the prefill inside `content`; a streamed one does not.
`reasoning_content` on the assistant message does NOT close the reasoning: the model keeps thinking.

**(b) Is the KV reused?** The prompt yes, the partial reasoning no. Whenever the first request was
**aborted** (what a client-side cut is), the continuation re-prefilled the reasoning that had been
generated:

| Request | prompt_n | cache_n | prompt_ms |
|---|---|---|---|
| 1st: prompt 3984 tokens, cut by `length` at 120 tokens (not aborted) | 3984 | 0 | 5376 |
| 2nd: + partial + closing, `continue_final_message` form | 29 | 4096 | 206 |
| 2nd: same, default form | 157 | 3968 | 569 |
| After an **abort** at 400 tokens, waiting for both slots idle, `continue_final_message` | 507 | 3968 | 1408 |
| After an abort at 400 tokens, waiting idle, default form | 483 | 4096 | 996 |
| After an abort at 400 tokens, continuation **at once** | **4497** | **0** | **6108** |
| e5 Q0, abort at 300, continuation at once | 4346 | 0 | about 10 s total |
| e5 Q1 / Q3, abort at 300, continuation at once | 468 / 462 | 3840 | - |

The reasoning generated before an abort is not kept in the cache (the continuation re-prefills it:
at a budget of 2500 tokens that is 3 to 4 s, at 8000 about 10 s), and an immediate continuation can
land on the other slot and lose the whole prompt (about 60 s on a 40k-token prompt). A wait for the
slot is not something brain-assist can do through LiteLLM. With 2 slots and unrelated prompts in
between the prompt itself stayed cached (cache_n 3968 after 1 and after 2 other 4000-token prompts:
`--cache-ram 7168` holds them). **So the idea of the owner does not hold as a client-side cut**; the
saving is real only compared with #751 (partial prefill instead of a full prefill plus a redo).

**(c) Quality and time of a closed reasoning** (4 questions: arithmetic, code, logic, planning; thinking
`high`, `max_tokens` 2500). All answers were coherent and correct where checkable.

| Question | Unbounded | `thinking_budget_tokens: 300` (server) | Client cut at 300 + continuation |
|---|---|---|---|
| Trains (arithmetic) | stop, 662 tok, 14.9 s | stop, 472 tok, 8.1 s | 15.6 s (cache miss, see above) |
| Python intervals | **length**, 2500 tok, 52.8 s, no end | stop, 1787 tok, 33.6 s | 26.6 s |
| Three boxes (logic) | stop, 578 tok, 12.5 s | stop, 434 tok, 8.0 s | answered before the cut |
| 5-point plan | stop, 1440 tok, 33.8 s | stop, 786 tok, 17.6 s | 13.4 s |

The server-side budget keeps `cache_n` at 3968 and `prompt_n` at 13-57 in all four (nothing to
prefill again). Without the field, the same model at `max_tokens` 500 on a puzzle used all 500 tokens
reasoning and never answered (`length`); with `thinking_budget_tokens: 60` it closed at about 60 and answered
(`reasoning_budget`, `thinking_budget` are NOT honoured; `thinking_budget_tokens` and
`reasoning_budget_tokens` are).

**Through LiteLLM** (from the brain-assist container, alias `eri-high`, the key read from the
environment and never printed): without the field `finish_reason=length`, 600 tokens of reasoning,
no answer; with `thinking_budget_tokens: 60` `finish_reason=stop`, 373 tokens, answer present,
`timings` returned. LiteLLM forwards the field as it is.

**(d) Two slots, other turns.** The server runs `--parallel 2 --kv-unified --cache-ram 7168`. The
server-side budget needs nothing from the slots (one request). The client-side cut did (rows above).
Load while measuring: one request at a time plus at most one unrelated one; no heavy test.

### 696.3 Turning it on, and back

- On: `THINKING_BUDGET_TOKENS=2500` in the `brain-assist` environment (compose, at deploy time; not
  done by this PR). Why 2500: the measured reasoning of ordinary questions is 250-2000 tokens, the
  runaway steps of the audit are 4000-8400, and the effective cap is `max_tokens - 1024` = 2976 for
  a thinking step. Lower it (1500) only after an A/B with `assist/eval`: a harder task loses depth.
- Off / rollback: unset it or set `0` and recreate the container. No data to undo.
- To read the effect: `meta.trace.limits.thinking_budget` on a turn, and `timings.llm[].completion_tokens`
  before/after.

### 696.4 Tests and what is verified

`tests/test_thinking_budget.py` (fake LLM, no source inspection): the cap and the cases without a
budget (off, too small, thinking off, API model), the field present only when asked and never on the
non-streamed payload, the reasoning level untouched, the trace of a cut, and the unchanged default
turn. Checked against the real server and LiteLLM as above.

NOT verified: quality at scale (4 questions only; run `assist/eval` before leaving it on), the
behaviour with a 40k-token prompt and two real users in parallel, and streamed turns with the
budget through the whole app (only the direct route and a non-streamed LiteLLM call). The final
`thinking_budget` figure counts stream chunks, an approximation of tokens (MTP could pack more
than one token per chunk; in the measurements 300 chunks matched 300 tokens).
