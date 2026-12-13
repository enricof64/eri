## 927. Tool-output archive by id in long turns (2026-12-13, branch `docs/memory-ideas`)

**Design only, nothing implemented.** Born from the survey of TencentDB Agent Memory
(`docs/design/2026-12-memory-ideas-tencentdb.md`, point 1; design and measurements plan there). A turn that makes many tool calls
(a specialist agent's consult, a long-job subtask, Deep Search steps) keeps every raw result in the prompt until the turn ends: with a
local model the quality drops well before the window is full (the owner saw it beyond roughly 87k tokens). This section specifies a
**per-turn archive**: when the prompt of a running turn crosses a threshold, the OLDEST tool results are replaced in the prompt by a
short stub with an id, the raw text stays in the server's memory, and the model gets one read-only tool, `read_tool_result`, to get
a piece of it back when it needs to check a detail. Off by default (`TOOL_ARCHIVE=off`); off means the same prompt bytes as today.

### 927.1 What exists today (read on `origin/main`, 2026-12-13)

- In a turn every tool result is capped centrally to `TOOL_OUTPUT_MAX_CHARS` (6000, per-tool override; `untrusted.cap`, SPEC §39) and
  stays whole in `st.messages` for the rest of the turn. Nothing reduces it inside the turn until the server refuses a step as too
  large (`budget.shrink_turn`, SPEC §142: this turn's tool results cut to `SHRUNK_TOOL_CHARS` = 2000, once).
- After the turn `_compact_turn` keeps results at 300 characters (800 for the search tools, 2400 per turn). §34 and §851 never feed tool
  results to the condenser (user text, answers and tool names only).
- A consult sub-turn (§117) is an ordinary turn with its own `ToolContext`, `CONSULT_MAX_STEPS` (6) steps, and returns only its answer
  (`CONSULT_RESULT_CHARS`); a background consult has `CONSULT_BG_MAX_STEPS` (12). A long-job subtask (§109) is one turn with
  `LONGJOB_STEPS` (20) steps. A step may carry several parallel calls, so 20 results fit in fewer steps.
- The prompt estimate exists (`budget.estimate`, calibrated per model on the provider's real `usage.prompt_tokens`) and the
  window per model (`window_for`, `CONTEXT_MARGIN`).

### 927.2 Contract

**Trigger.** Before each model step of a turn, `usage = budget.estimate(messages, tools)`. The archive acts when
`usage > min(TOOL_ARCHIVE_AT × usable_window, TOOL_ARCHIVE_MAX_TOKENS)`. Both terms are needed: on a 262k window a pure percentage
fires long after the quality cliff, and the cliff is per model, not per window. `TOOL_ARCHIVE_MAX_TOKENS` defaults to 0 = off
(only the percentage), and the operator sets it from the measurement of §927.6. The window per model is the one the context budget
already uses (§34, §142).

**What is archived.** Tool messages of the CURRENT turn, oldest first, until the estimate is at most
`TOOL_ARCHIVE_TARGET` (default 0.7) of the trigger. Never: the last `TOOL_ARCHIVE_KEEP_STEPS` steps (default 2) with their results,
results smaller than `TOOL_ARCHIVE_MIN_CHARS` (default 800: a stub would not be smaller), the tool results whose text carries an
instruction the loop must see (`load_tools` / skill loads, `ask_user` answers, approval cards, the same «whole» set `_compact_turn`
already keeps), image messages, and the results of `read_tool_result` itself. One batch per crossing (hysteresis by the target), so
the prompt is rewritten rarely, not at every step.

**The stub.** The `content` of the archived `tool` message becomes (English, an instruction to the model):

```
[archived t3 · web_search · 5821 chars · «first 160 characters, one line, secrets redacted»…]
Full text kept for this turn: call read_tool_result("t3") if you must verify an exact figure, name or date.
```

The stub is built **without a model call** (tool name, size, the first characters of the result with `\n` folded, the number of
items when the result is a list). A one-line LLM summary per step is phase 3 and only if the measurement says the mechanical stub is not
enough: it costs a call on a GPU that is already the bottleneck.

**The archive.** A dict on the turn's `ToolContext`: `id` (`t<n>`, per turn, in call order), tool name, the text the model would have seen
(already capped by §39), the untrusted label (`wrap_untrusted(label, …)` is applied again on read, the original label kept), the
step. In memory only, dropped when the turn ends (§927.4). Total size capped by `TOOL_ARCHIVE_MAX_BYTES` (default 4 MB); when
exceeded the oldest entries are dropped and their stubs say `no longer available` on read.

**The tool.** `read_tool_result(id, offset=0)`: read-only, no side effect, no approval, returns at most `TOOL_ARCHIVE_READ_CHARS`
(default 4000) from `offset` with a `[more: offset=N]` line, wrapped as untrusted data with the original label. Unknown id, another turn's
id, an expired entry: a tool result in words that says what to do («that result is not available any more: call the tool again with a
narrower request»), never an exception. It is **offered only after the first archiving of the turn**, appended **last** to the tool list (the
§851 pattern: the cached prefix of the tools block is not touched, and a turn that never crosses the threshold has the same tool block as
today). It counts as a normal step for `MAX_STEPS`; the loop guard (SPEC §23) applies to it as to any tool (same id three times = stopped).

**History.** `_compact_turn` rewrites a stub into `[archived tool result: «…» — no longer retrievable]` (no id: the archive is gone), so a later turn
never calls the tool on a dead id and the stub stays under the 300-character history cut.

**No map in phase 1.** Tencent keeps a Mermaid canvas of the task state. Here the stubs ARE the map (tool, size, opening), in call order,
inside the messages the model already reads; a separate state canvas is a second thing the model must keep consistent and the 2026-11
local-model benchmark (`docs/design/2026-11-15-local-dag-planning.md` §7) is the evidence against structure the harness adds around the loop. Phase 3
may add one plain-text ledger line per step if the measurement asks for it; never Mermaid for the local model.

### 927.3 Where it applies, and the interactions

| Place | Behaviour |
|---|---|
| Chat turn, voice turn, channels | Applies (same loop, `orchestration/loop.py`). Voice turns rarely cross the trigger. |
| Consult sub-turn (§117) and background consult | **The first target.** Its own `ToolContext`, so its own archive: ERI's turn cannot read a sub-turn's ids and the sub-turn cannot read ERI's. ERI still gets only the answer, so the parent prompt is unaffected. |
| Long-job subtask (§109) | One turn per subtask, one archive per subtask. The condensed results kept in `meta.results` (`LONGJOB_RESULT_CHARS`) are the model's answers, not raw outputs: untouched. |
| Deep Search / research tasks | Their own pipeline (`research*.py`) caps and reads sources outside the chat loop: out of scope. |
| Session board (§779) and ERI Code (Pi, §372, §141) | Out of scope: other engine, other compaction. The board's ledger is a different object (a card list the person edits); nothing here reads or writes it. |
| `shrink_turn` (§142) | Stays as the last resort after a refused step. When the archive is on, it runs first and `shrink_turn` finds less to cut. |
| Condensation (§34, §851) | Unchanged: it never sees tool results, so it never sees the archive. |
| Cloud models | Same code; the percentage term uses the cloud window (`CONTEXT_MAX_TOKENS_CLOUD`); the cache-marker logic (§373) puts the rolling breakpoint on the last user/tool message, so an archive batch costs one cache write. |
| Ephemeral chat (§713), eval turns (§162.3) | Work the same (the archive never leaves memory); an eval case can pin a low trigger to test it. |

**Prompt-cache cost, said plainly.** Rewriting an earlier tool message changes the prompt from that message on, so the local server
re-prefills everything after the first rewritten message. That is why it is oldest-first, one batch per crossing, with a target below the trigger.
Whether the saved decoding at a shorter context pays for the re-prefill is a measurement (§927.6), not an assumption; the 50 % «mild» pass of the
Tencent design would be re-prefilling often and is not copied.

### 927.4 Privacy and retention

- **Phase 1 stores nothing.** The raw results live in the memory of the brain-assist process for the duration of the turn, in the same object
  that already holds them in `st.messages`; the turn's end (any end: answer, cancel, error, restart) drops them. No file, no database row, no
  new erase path is needed.
- Same classification as the turn: a turn marked private (`has_private_context`), a space or project scope, a shared account: nothing changes, because
  the data does not leave the turn. `read_tool_result` is bound to the turn's own `ToolContext`: there is no argument that names another turn,
  user or scope.
- **Never in** `toollog` (it logs one line per call with summarised arguments and a count), the trace (only counts: archived results, chars,
  `read_tool_result` calls), the live bus, push notifications, the step labels the apps show, the event stream. The id and the size may appear in
  the stub; the text never appears outside the model's prompt.
- Results of health tools (`MEMORY_END_SENSITIVE_TOOLS`, `oapi__health__*`, `terapia_*`) are archived and read exactly like the others in memory;
  they are never eligible for any persistence added later (§927.7).
- Retrieved text is re-wrapped as untrusted data with its original label (§39, §693): a hostile page read at step 3 is not promoted to
  instructions by being read again at step 12.
- Nothing goes to an external service: the stub is mechanical, no model is added.
- **If a later phase persists the archive** (a turn resumed after a restart, a long job crossing a restart), it is one SQLite table under `DATA_DIR`
  with a `user_id` column, so `erase.py`'s sweep and `tests/test_erase.py` cover it without a hand-kept list (a loose `refs/*.md` file would not be
  swept), file mode 0600 (`datadir.secure`), a TTL of the turn plus `TOOL_ARCHIVE_TTL_S`, and no health-tool results. Not built here.

### 927.5 Configuration

| Variable | Default | |
|---|---|---|
| `TOOL_ARCHIVE` | `off` | `off`, `shadow` (compute what would be archived and log counts only, change nothing), `on` |
| `TOOL_ARCHIVE_AT` | 0.5 | fraction of the usable window |
| `TOOL_ARCHIVE_MAX_TOKENS` | 0 | absolute trigger per model (0 = percentage only); set from the measurement |
| `TOOL_ARCHIVE_TARGET` | 0.7 | after a batch the estimate is at most this fraction of the trigger |
| `TOOL_ARCHIVE_KEEP_STEPS` | 2 | most recent steps never archived |
| `TOOL_ARCHIVE_MIN_CHARS` | 800 | smaller results are left whole |
| `TOOL_ARCHIVE_READ_CHARS` | 4000 | per `read_tool_result` call |
| `TOOL_ARCHIVE_MAX_BYTES` | 4194304 | per turn |
| `TOOL_ARCHIVE_TOOLS` | (all) | optional allow/deny list of tool names, for a result that must always stay whole |

`shadow` is the first rollout step: it measures how often the trigger would fire and how many characters it would move, with no change to a prompt.
Rollback is the variable (`off`): same bytes as today, goldens unchanged.

### 927.6 Tests and measurement (expected)

Offline (normal CI, no model): trigger = min of the two terms; oldest-first, keep-steps and min-chars respected; the «whole» set never archived;
stub shape and size, redaction of a secret in the opening; one batch per crossing (no rewrite at the next step); tool offered last and only after an
archive, absent when off or never crossed (tool block and prompt byte-identical, goldens); `read_tool_result`: offset paging, wrong id, expired
entry, another turn's id refused, result re-wrapped with its label, no text in toollog / trace / livebus / push (a canary string); `_compact_turn` rewrite of
the stub; consult sub-turn archive isolated from the parent's; erase sweep unaffected (nothing persisted); property test: for any sequence of results the
message order and `tool_call_id` pairing are preserved.

Measurement (a model, the owner's GPU; the design doc §3 has the protocol): replay a set of long tool turns, flag off vs on, same seeds. **Ship rule,
written before the run:** default `on` only if (a) on turns that cross the trigger the task success is at least 10 points above the plain loop, (b) on turns
that do not cross it nothing differs, (c) `read_tool_result` is called at most once per archived result on average and repeated identical tool calls are not
more than twice the plain loop's (the 2026-11 benchmark lost on exactly that: 340 repeated calls against 4), (d) the added wall time is under 15 %.
Otherwise it stays an opt-in setting. Not verified by this section: the real size of the prompts of the case that motivated it (the design doc says how to read
it from the trace), any model's behaviour with the stub.

### 927.7 Phases (small PRs, each behind `TOOL_ARCHIVE`)

1. Counters only (`shadow`): trigger evaluation per step, how many turns would cross, chars that would move; trace fields. No prompt change.
2. The archive, the stub, `read_tool_result`, `_compact_turn` rewrite, flag `on`, tests of §927.6.
3. Only if the measurement asks: a one-line summary per archived step by the batch model, an optional plain-text ledger, a persisted archive for resumed
   turns (SQLite under `DATA_DIR`, §927.4).

Not done on purpose: no Mermaid canvas, no 50 % «mild» pass, no archive across turns, no tool results fed to the condenser, no file store.
