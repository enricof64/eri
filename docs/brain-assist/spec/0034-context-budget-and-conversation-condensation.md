## 34. Context budget and conversation condensation (2026-10-12, branch `feat/chat-condensation`)

Until now a chat turn sent the last `HISTORY_TURNS` (6) whole turns and DROPPED
the older ones with no summary: a long chat forgot its beginning. ERI Chat now
works like Claude / Pi: the context is budgeted in tokens, the oldest turns are
condensed into a running summary, and the clients show how full the context is.
Code: `assist/context.py`, `orchestrator.start_turn` (pre-flight), history
service (`condensed_state`, `save_condensed`, `context_info`, `condense_now`).
Tests: `tests/test_context.py`.

### 34.1 Token budget

A turn's prompt = system prompt + tool schemas + (summary) + verbatim turns +
new user message. Before the first LLM call it is **estimated** (chars / 3.5,
images 800 tokens, tool calls counted), multiplied by a per-model factor learnt
from the provider's real `usage.prompt_tokens` of each turn's first call (EMA;
ratios outside 0.3–3 are ignored: a server counting only uncached tokens).

The **window** of the model (`context.window_for`), first match wins:
`CONTEXT_WINDOWS` (`model=tokens,…`) → LiteLLM `/model/info`
(`max_input_tokens`, read at startup and refreshed by the supervised worker
`context_windows` every `CONTEXT_WINDOW_REFRESH_S`; a turn never waits for
it: before the first read it uses the next sources) → model registry (only a registry *file* or
a paid model: the built-in local entries carry a placeholder) →
`CONTEXT_WINDOW_DEFAULT`. It is then capped by `CONTEXT_MAX_TOKENS` — or, for a
**paid / cloud model** (registry `paid`), by `CONTEXT_MAX_TOKENS_CLOUD` (default
262 144, configurable up to the provider's real window) — (default
32 768: local prefill speed, not the model's limit, is what makes a long prompt
expensive here; 0 = no cap). The answer's room (`max_tokens` of the turn,
≥ 1 024) is reserved.

### 34.2 Rolling summary

**In the background, after a turn** (harness review 2026-10-13, #7), when what
the next turn starts from is over `CONTEXT_PRECONDENSE_AT` × window (default
0.70), or there are more than `CONTEXT_MAX_TURNS` verbatim turns (default 40);
**in the turn (pre-flight) only as a fallback**, when the estimate is over the
hard `CONTEXT_CONDENSE_AT` × window (default 0.80, local and cloud alike), or the prompt + reserve
would not fit at all, and no background summary is ready. The rules of the
cut are the same:

- the history is cut **only at user messages** (`turn_groups`): a tool call is
  never separated from its result;
- the last `CONTEXT_KEEP_TURNS` turns (default 4) stay verbatim — fewer if they
  alone exceed 60 % of the threshold, never fewer than one unless that one
  cannot fit the window;
- the older turns are folded into the summary by `CONDENSE_MODEL` (default
  `CHAT_HISTORY_TITLE_MODEL`, then `ASSIST_MODEL`): **summary of summary + the
  dropped turns**, in ONE call: the turns are batched into a transcript
  capped at `CONTEXT_CONDENSE_INPUT_CHARS` (each turn gets a fair share of
  the cap, long ones are clipped); it keeps
  decisions, facts, numbers, recipes/codes/links (verbatim), stated
  preferences, open questions; at most `CONTEXT_SUMMARY_TOKENS` × 4 characters;
- the client sees `status` «Condenso la conversazione…» and then the event
  `{"type": "context_condensed", turn_id, conversation_id, dropped_turns,
  reason, summary_chars}` (WebSocket), rendered as a subtle divider
  «Conversazione condensata»; `timings.context` says why and how much.

A failed condensation (model down, empty answer) keeps the turns and the old
summary; only when the prompt could not fit the window at all are the oldest
turns dropped without summary (the old behaviour, as a last resort).

**Background pass.** `context.schedule` runs after the turn is recorded: it
plans the cut on a snapshot (the privacy filter of 34.5 applies there) and
queues a job for the supervised worker `context_condense` (§3 workers,
`CONTEXT_BG_CONCURRENCY` jobs at once). Single-flight per conversation (per
session when unrecorded): no second job while one is queued/running or while a
summary waits on the session. The job persists the summary (34.3) and parks it
on the session; the next turn applies it with no LLM call (`take_ready`) and
emits `context_condensed` with `reason: "background"`. A generation counter
per conversation, plus the stored `upto_id`, discard a background result made
stale by a newer condensation (manual, in-turn, another device). A turn over
the hard limit with a job of its session in flight waits for it (≤
`CONDENSE_TIMEOUT_S`) instead of condensing a second time. Over
`CONTEXT_PRECONDENSE_AT` but under the hard limit, a turn never condenses.
The usage payload of the turn that scheduled it has `condensing: true`;
`GET …/context` has `condensing` while a job is in flight.

**Backoff.** A failed automatic condensation (background or in-turn) is not
retried before `CONTEXT_CONDENSE_BACKOFF_S` (default 60 s), doubling at each
consecutive failure up to `CONTEXT_CONDENSE_BACKOFF_MAX_S` (default 1 h);
persisted per conversation (migration 9: `condense_failures`,
`condense_retry_at` on `conversation_context`), in memory for unrecorded
sessions; a success clears it. During a backoff a turn over the threshold
goes on with its verbatim turns (`timings.context.error: "backoff"`), one that
cannot fit the window drops the oldest turns without summary. `/compatta` and
«Condensa ora» ignore the backoff.

**Injection**: the summary is a labelled user/assistant pair right after the
system prompt (`[Riassunto della parte precedente di questa conversazione …]` /
«Ok, ho presente il riassunto…»), marked `_ctx` and stripped of private keys
before the call. Never in the system prompt: tools + system stay byte-identical
and cached (SPEC 1.4); the pair itself stays cached until the next
condensation. The legacy rolling summary of §16 (`CHAT_HISTORY_SUMMARY`,
injected in the user message) was removed on 2026-10-13; a summary it left on
an old conversation still seeds that conversation's first condensation.

**Manual**: the text `/compatta` (also `/condensa`, `/compact`) condenses now
(at least one turn; no model turn, nothing recorded, the answer says what
happened), and `POST /v1/history/conversations/{cid}/condense` («Condensa
ora» in the clients).

### 34.3 Persistence, branches, sessions

History store, migration 8, table `conversation_context` (one row per
conversation, `ON DELETE CASCADE`): `summary`, `upto_id` (last stored message
covered), `condensations`, `condensed_at`, `usage` (JSON of 34.4). The
conversation's own `summary` field (lists, exports) follows, clipped to 1 500
characters.

- The summary applies to a branch only if `upto_id` is on it: editing a message
  above it (or a new root) continues WITHOUT it.
- A fresh session (restart, another device) reloads the summary + the messages
  after `upto_id` (at most 200 turns; the first turn condenses what is over the
  budget). History messages carry `_mid` (stored id) for this.
- A live session that still holds turns another device (or «Condensa ora»)
  has condensed drops them at its next turn and takes the stored summary.
- Unrecorded sessions keep their summary in memory only.

### 34.4 Usage reporting

After each turn: `TurnResult.context` → `done.context` (WebSocket) and
`context` in the REST answer:

```json
{"used_tokens": 12400, "window_tokens": 32768, "percent": 37.8,
 "condense_at": 0.75, "condensed": false, "model": "eri-tastiera",
 "source": "provider", "turns": 7, "last_prompt_tokens": 13020, "at": 1760000000.0}
```

`used_tokens` is what the NEXT turn starts from (system + tools + summary +
history), calibrated (`source: provider`) or not (`estimate`).
`condensed` = this turn condensed. Stored with the conversation:
`GET /v1/history/conversations/{cid}` has `context` (adds `estimated`,
`condensed` = a summary is active, `condensations`, `condensed_at`, `auto`,
`summary_chars`, `upto_id` = last message the summary covers: the clients draw
the divider «Conversazione condensata» right after it); `GET …/{cid}/context[?summary=true]` returns it alone (with
the summary text). A conversation never measured gets an estimate
(`estimated: true`, 3 000 tokens of system + tools assumed).

### 34.5 Multi-user and privacy

- The summary belongs to the **conversation** (and so to its owner): members of
  a shared account read and condense it like the transcript (`readable`); 404
  for anyone else; 409 on a read-only conversation, `context.busy` while a turn
  runs, `context.nothing_to_condense` on an empty one.
- The condenser reads only the conversation's own turns: user text, answers,
  tool NAMES and `remember` facts — never tool results, never images, never the
  speaker's personal memories/prefetch blocks (they are not in the history).
  A turn that used `mail_*` tools is passed without its answer (as §14's
  end-of-conversation memory); secrets (tokens, `password=…`, keys) are
  redacted before and after the call (`project_local.redact`).
- End-of-conversation memory (§14) is untouched.

### 34.6 Configuration

The window caps (local, cloud), the safety margins (local, cloud) and the condensation share are also editable by the admin in the dashboard (**Sistema > Modelli > Finestra di contesto**): mem0-api `GET/PATCH /v1/settings/context` (admin; key `context` in `brain_settings`; caps 1 024-1 000 000 tokens, margins 0-50 %, condensation 30-95 %; `null` clears a value), read by brain-assist from `/v1/internal/settings/context` every minute (`context.refresh_settings`). A value set there wins over the environment; an empty field falls back to the variables below. The cloud cap is configurable (e.g. 1 000 000 for a 1M-token model).

| Variable | Default | |
|---|---|---|
| `CONTEXT_CONDENSE_AT` | `0.80` | share of the window that triggers condensation (0.3–0.95) |
| `CONTEXT_KEEP_TURNS` | `4` | turns kept verbatim after a condensation |
| `CONTEXT_MAX_TURNS` | `40` | hard cap of verbatim turns (over it: condense); 0 = budget only |
| `CONTEXT_MAX_TOKENS` | `32768` | cap on the window used (0 = the model's window) |
| `CONTEXT_MAX_TOKENS_CLOUD` | `262144` | same cap for paid / cloud models (0 = their window; raise it for 1M-token models) |
| `CONTEXT_MARGIN_CLOUD` | `0` | safety margin of paid / cloud models (`CONTEXT_MARGIN`, 15 %, stays for local ones) |
| `CONTEXT_WINDOW_DEFAULT` | `32768` | window of a model with no known figure |
| `CONTEXT_WINDOWS` | — | `model=tokens,…` overrides |
| `CONTEXT_WINDOW_LOOKUP` | `on` | read `max_input_tokens` from LiteLLM `/model/info` |
| `CONDENSE_MODEL` | `CHAT_HISTORY_TITLE_MODEL` / `ASSIST_MODEL` | e.g. `eri-fast` for a quicker condensation |
| `CONDENSE_TIMEOUT_S` | `120` | |
| `CONTEXT_SUMMARY_TOKENS` | `1200` | summary size (× 4 characters) |
| `CONTEXT_CONDENSE_INPUT_CHARS` | `24000` | size cap of the transcript of the (single) condenser call |
| `CONTEXT_BG_CONDENSE` | `on` | condense in the background after a turn (off = always in the turn) |
| `CONTEXT_PRECONDENSE_AT` | `0.70` | share of the window that schedules the background condensation (≤ `CONTEXT_CONDENSE_AT`) |
| `CONTEXT_BG_CONCURRENCY` | `2` | background condensations running at once (all conversations) |
| `CONTEXT_CONDENSE_BACKOFF_S` | `60` | wait after a failed condensation, doubled per consecutive failure |
| `CONTEXT_CONDENSE_BACKOFF_MAX_S` | `3600` | backoff ceiling |
| `CONTEXT_WINDOW_REFRESH_S` | `600` | refresh period of the LiteLLM context windows |

`HISTORY_TURNS` applies only to the stateless OpenAI-compatible endpoint,
whose history comes from the client. `CONTEXT_MODE=turns` (the old cut at
`HISTORY_TURNS`) was removed on 2026-10-13; the variable is ignored.

**Limits.** The condensation normally runs in the background after the turn;
a turn still waits for it (one cheap-model call, up to `CONDENSE_TIMEOUT_S`)
when it crosses the hard limit with nothing ready — e.g. one very long message,
or a background job still running. Jobs live in memory: a restart loses the
queued ones (the next turn schedules again). The estimate is approximate until the first turn of a
model is measured. One summary per conversation: it follows the branch that
last condensed (other branches fall back to their verbatim turns).

ERI Code (Pi in the code-runner) is not driven by this module, but its automatic-compaction threshold is the same
`CONTEXT_CONDENSE_AT` setting, applied to the provider's window: see §372.
