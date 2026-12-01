## 23. Step timeline and loop guard (2026-10-07, branch `feat/chat-step-timeline`)

ERI Chat (Android and web) shows, above an answer, the condensed steps that produced it — so
it reads nicely and a loop is visible at a glance. Server module: `assist/steps.py`.

### 23.1 Steps
A step is `{id, kind, …}`; a step whose `id` is already known **replaces** it (a tool goes
`running` → `ok`/`error`).

| `kind` | Fields | Shown as |
|---|---|---|
| `reasoning` | `status` running\|ok, `ms`, `text` (≤8000 chars since §36.2, when the backend streams `reasoning_content`, e.g. `eri-high`) | «Ha pensato per N s ›» (expand → text) |
| `tool` | `name`, `args` (summary as in the tool log: no secrets, blobs or message bodies), `status` running\|ok\|error, `ms`, `results` (count), `error` | «Ha usato <tool> (n) ›», consecutive calls of the same tool grouped (expand → each call; errors in red) |
| `text` | `text` (≤600 chars): interim answer written before a tool call | inline text |
| `loop_detected` | `tool`, `count` | amber «Possibile loop: <tool> ripetuto N volte» |

Tool **results are never sent nor stored** (same rule as the history, §16: names and counts
only). At most 40 steps per answer.

- **Live**: WebSocket `{"type":"step","turn_id","step"}`, in order of occurrence. An interim
  `text` step means «the text streamed so far moved into the timeline»: clients clear the live
  bubble. On `attach` (§16.8) the steps so far are replayed (latest version of each) with
  `"replay": true`, and a replayed `text` step must NOT clear the text (the `turn_state`
  snapshot already excludes it).
- **Stored**: `messages[].steps` on the assistant message (`GET /v1/history/…`), and `steps`
  in the REST `/v1/assist` answer. Old messages have none: clients fall back to `tools`.

### 23.2 Loop guard
Inside one turn (before, only `MAX_STEPS` bounded it):
- the same tool with the same **normalized** arguments (key order, case and whitespace do not
  count) executed **3 times**, or
- the same tool executed **5 times** with a result already seen in this turn

is a loop. The call's tool result gets a note for the model («stai ripetendo X: fermati e
rispondi con quello che hai o chiedi all'utente»), a `loop_detected` step is emitted and
`timings.loops` records it. If the model calls that tool **again**, the call is not executed
(every pending call gets a «not executed» tool answer, so the history stays valid) and the
turn ends with an honest message («Mi fermo qui: stavo ripetendo …»); `timings.loop_stopped`
names the tool.


#### read_url (2026-12-01)
Judged apart: no cap on the number of DIFFERENT pages. Same page (URL, query, offset) read
`READ_URL_SAME_LIMIT` (3) times: the next attempt is refused for that page only
(`loop_detected` step, `reason: same_page`). `READ_URL_FAIL_BUDGET` (10) failed reads per turn:
further reads refused (`reason: read_errors`). `READ_URL_NOT_FOUND_NUDGE` (2) 404s in a row with
no `web_search` between: a note tells the model to search. The web client words the warning
after `reason`.
