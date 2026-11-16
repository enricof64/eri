## 90. ERI Code live activity: what the agent is doing right now (2026-10-19, branch `feat/eri-code-activity`)

A waiting session showed only «sta ragionando…», which could not tell a queue from a model swap,
a long prompt being read, a reasoning model thinking, or a retry. Every client of a Code session now shows
**one live line** with the real phase, the time spent in it and its numbers (tokens, tokens per second,
prefill progress), plus what is ahead in the queue when that is known.

### 90.1 The `activity` event (runner → brain-assist SSE relay → clients, unchanged relay)

`{"type": "activity", "seq", "ts", "phase", "elapsed_ms", …detail, "llm"?: {…}}`

- **Ephemeral.** Not written to `events.jsonl` and not in the history; in memory it **replaces** the previous
  `activity` event, so a long session does not pile them up. A client that attaches later gets the current
  one (and `activity` in `GET …/sessions/{id}`, `null` when the session is not active). Older clients ignore it.
- **`elapsed_ms`** is the time already spent in the phase when the event left the runner: clients add the time
  since they received it (no clock comparison between server and phone).
- **seq.** Activity events take seqs like any event. Because they are not in the log, a runner restart resumes
  at the last logged seq **+ 1000** (`ACTIVITY_SEQ_GAP`): a client that saw them never drops a new event as
  «already applied».
- **Rate.** Phase changes at once; counters (tokens, prefill) at most about once a second.

| `phase` | Detail | Known by |
|---|---|---|
| `queued` | `position`, `length`, `ahead: [{kind: code, own, state: running\|queued, title?}]` | runner GPU slot (§25.8). Another person's session is only «another session»: `title` only when `own` |
| `starting` | | runner: the sandbox container is starting |
| `requesting` | | runner after a prompt / a tool result; egress once the call is sent and nothing more is known (a cloud model) |
| `waiting_turn` | `llm.interactive` = chat/voice turns in flight | egress, the §25.8 priority wait |
| `loading_model` | `llm.loading` = the llama-swap model | egress → llama-swap `GET /running` (`starting`, or the model not loaded yet) |
| `model_busy` | `llm.slots {busy, total}` | egress → llama.cpp `/slots`: every slot serves someone else (a chat, a cron job, another session) |
| `prefill` | `llm.prefill {done, rate, total, estimated, cached?}` (when our slot is recognised), `llm.slots` | egress → `/slots`: a slot whose read-prompt count grows between two probes, not past our size estimate by more than 40 % |
| `thinking` / `generating` | `llm.think_tokens`, `llm.tokens`, `llm.tps`, `llm.ttft_ms` | egress: the reasoning / answer deltas of the stream it relays (tokens ≈ chunks; the final `usage` is exact) |
| `processing` | `llm.last` | egress: the call ended; the next step is about to start |
| `tool` | `tool`, `args` (the §25.5 summary, ≤ 160 chars) | runner: Pi `tool_execution_start` … `end` |
| `waiting_approval` | `tool`, `args` | runner: a phone approval is pending (§25.6); the previous phase comes back after it |
| `retrying` | `attempt`, `max`, `delay_ms`, `error` | runner: Pi `auto_retry_start` |
| `model_error` | `llm.error {status, code}` | egress: the upstream answered an error |
| `compacting` | `reason` | runner: Pi `compaction_start` / «Compatta ora» |
| `idle` | | runner: the run ended (after `done`) |

`llm` (from the egress proxy, when known): `model`, `upstream` (the llama-swap id), `calls` (model calls of the
session seen by this egress), `call_ms`, `tokens`, `think_tokens`, `tps`, `ttft_ms`, `prefill`, `slots`,
`interactive`, `loading`, `usage {prompt, completion, cached}`, `error`, and **`last`** = the previous call:
`{model, upstream, prompt, cached, completion, ttft_ms, gen_ms, wait_ms, total_ms, tps}`. While the runner knows
better (`queued`, `starting`, `tool`, `waiting_approval`, `compacting`) an egress update only refreshes `llm`.

### 90.2 The egress proxy follows each call (`code_runner/activity.py`)

- In `POST /v1/chat/completions` it keeps, per session, a small tracker: begin (model, a prompt-size estimate =
  characters of messages + tools as JSON ÷ the session's characters per token, learned from the previous call's
  `usage`, 3.5 at first), the priority wait, the request sent, LiteLLM's headers
  (`x-litellm-model-name`, `x-litellm-model-api-base`: the llama-swap model behind an alias, learned only when the
  api base **is** `CODE_LLAMA_SWAP_URL`), every streamed delta (`reasoning_content`/`reasoning` → thinking;
  `content`/`tool_calls` → generating), the final `usage` (`stream_options.include_usage`, with
  `prompt_tokens_details.cached_tokens`), an error chunk. **No text is kept**: counts and timings only.
- **`GET /activity/{sid}?after=<v>&wait=<s ≤ 25>`** — a long poll answered when the tracker's version passes
  `after` (or at the timeout). Credential: the session's own egress token (`ecs1…`, §25.1) whose `sid` must be
  the path's; 401 otherwise. The runner holds that token (it minted it for the sandbox) and runs **one** long
  poll per running session, only while its engine container lives.
- **llama-swap probe** (only with `CODE_LLAMA_SWAP_URL`, e.g. `http://llama-swap:8080`; empty = off): while a
  call waits for its first token, once a second: `GET /running`; then, **only when that model is `ready`**,
  `GET /upstream/<model>/slots` (an upstream route of an unloaded model would make llama-swap load it). It stops
  at the first token. A `/slots` that is disabled (`--no-slots`) or fails is ignored. Measured on the
  everyday driver: while a slot reads a prompt, its `n_prompt_tokens(_processed)` grow (they are not the total)
  and `n_decoded` keeps the previous task's value, so «reading» = the count grew since the previous probe; the
  total shown is our estimate (`estimated: true`), the rate is tokens/s of prefill.
- State per session is dropped after an hour without calls. LiteLLM drops llama.cpp's `timings`, so the
  numbers are measured at the proxy (TTFT, generation time) plus LiteLLM's `usage`.

### 90.3 Clients

- **Activity line** above the composer (Android `app-chat` Code, web chat Code): the EriOrb v2 (thinking while
  the model works, idle while waiting, error on `model_error`), the phase in words, the seconds in it (ticking
  locally), and the numbers: `42 tok/s · 380 token`, `prefill 4.1k/9.8k`, `in coda: 2° (davanti: un'altra
  sessione)`, `riprovo 1/3 tra 4 s`. Tapping it opens the details: the last call (`↑ prompt (cached) ↓ completion ·
  TTFT · tok/s`) and the session totals.
- **Welcome banner** (QuERI, the ERI Code mascot, a 25×25 pixel duck) at the top of every session, like a CLI
  splash: project · branch, model, workflow and permission mode, access (sandbox / full access / server).
  `full_access` (bool) is a new session field (runner config `CODE_FULL_ACCESS`), passed by brain-assist.
- **Terminal identity** (superseded by §92: the person's message is now the chat's bubble; the rest stays as accents): the person's message is a prompt
  line (`❯ …` on `s2`, full width) instead of a chat bubble; paths, models, numbers and the banner in Geist Mono;
  the «sta ragionando…» line is shown only when the server sends no `activity` (an older runner).
- Android: `app-chat` `code/CodeActivity.kt` (state, pure formatting), `code/QueriPixels.kt` (the 25×25 grid,
  drawn as squares), `ui/CodeTerminalUi.kt`; debug gallery screens `code-session[-prefill|-queued|-tool|-retry|-thinking|-new]`.
  Web: `js/chat/code.js` (`activityView`, `bannerFacts`), `js/chat/queri.js` (inline SVG), `js/chat/code-ui.js`.

### 90.4 Configuration

code-egress: `CODE_LLAMA_SWAP_URL` (optional; the llama-swap base URL reachable from code-egress). Nothing else:
the runner reaches the egress at `CODE_EGRESS_URL` without `/v1`.

