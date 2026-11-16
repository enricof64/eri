## 155. Loop guard: progress is new data, and a stopped turn still answers (2026-11-04, branch `fix/loop-guard-args`)

**Why.** A specialist agent with a server MCP investigated four failing cron checks correctly — 13 `run_readonly` calls, each with a different `ls`/path and each returning new data — and was stopped with «Mi sono fermato: ho chiamato «run_readonly» 13 volte di seguito senza fare progressi», with nothing of what it had found. The rule «the same tool 5 times with a successful result already seen twice» counted the stale results **anywhere in the turn**: two folders that printed the same thing were enough. And a stopped turn always ended with the canned message, never with the findings.

### 155.1 What counts as no progress (`steps.LoopGuard`, all agents and main ERI)

- A call brings **nothing new** when its normalized arguments were already used for that tool in the turn (with the result too, for the result-keyed actions of §113), or its successful result was already seen. Failures with new arguments are not «nothing new» (they count apart, as before).
- **Loops:** the same call `SAME_ARGS_LIMIT` (3) times — 2 for the create tools of `PER_TOOL_SAME_ARGS` — which also catches an A/B/A/B alternation (A's third call); the same tool from `SAME_TOOL_LIMIT` (5) calls on when its last **`STALE_STREAK` (3) calls in a row** brought nothing new; 5 failures of it in a row. Different arguments with new data are progress however many; a stale result now and then between them resets nothing but no longer adds up.
- §151's `WAIT_TOOLS` (`background_task_status`: 10) unchanged.

### 155.2 Step budget

The per-turn budget is still `max_steps` (`MAX_STEPS`, or the channel's: a long job's subtask, a consult). On the **last step with tools** the model gets `NEAR_LAST_STEP_NOTE` («One step with tools is left… then you will have to answer with what you have»), when the budget is at least 3; the step after offers no tools with `LAST_STEP_NOTE` (as before).

### 155.3 A stopped turn answers with its findings

When the model calls a tool the guard flagged, the calls are not run (their tool result: «Not executed: this call repeats earlier ones; the tool is stopped for this turn.»), `timings.loop_stopped` is set as before, and the model gets **one more step without tools** with `LOOP_WRAPUP_NOTE` («<tool> was stopped… Answer now with what you found so far, say what you could not check, and offer to go on»). Its answer is the reply (`timings.loop_wrapup: ok`); only when that step says nothing the turn ends with the §81 message (`timings.loop_wrapup: empty`). A consult whose sub-turn was stopped is still not relayed (§154.3): ERI gets the agent's findings with the note that it stopped.

