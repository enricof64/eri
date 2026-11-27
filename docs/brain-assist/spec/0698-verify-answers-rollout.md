## 698. Answer check: shadow, then on (rollout plan) (2026-11-27, branch `docs/verify-answers-plan`)

Audit of 2026-11-27, item 10. The answer check of §162.4 (`VERIFY_ANSWERS`) is written
and tested but off in production (`0`). This section states what `shadow` really does
(read in the code, and now covered by tests), makes its outcome observable (before,
it was not stored anywhere: a week of `shadow` would have measured nothing) and fixes the
plan to switch it on. NOTHING is switched on by this section: no compose or server
change. The mode stays `0` until the person decides to start phase 1.

### 698.1 What `shadow` does (verified in `assist/verify.py`, `orchestration/loop.py::_verify`)

- When: at the end of a turn, after the answer is final and already streamed, for a
  TEXT turn (`input_kind == "text"`: spoken turns are skipped) that executed at least one
  tool, did not end on a question card, and whose answer states a number of 2+ digits
  or a quotation. A turn without tools or without numbers makes no extra call.
- What: one extra LLM call on `VERIFY_MODEL` or the default model, NO tools, the
  excerpts of the sources around the answer's numbers (at most `VERIFY_SOURCE_CHARS`,
  5000) plus the draft (6000 characters): about 1.5-3k input tokens, at most
  `VERIFY_MAX_TOKENS` (260) out, hard timeout `VERIFY_TIMEOUT_S` (12 s).
- Effect on the answer: none. In `shadow` nothing is added to the text, nothing goes to
  `on_delta`, history stores the plain answer (tests). Any failure (timeout, bad
  JSON, model error) is caught: the turn goes on and the outcome says `error`.
- Declared cost: the call is awaited inside the turn, so the turn's end (the `done`
  event, history record) comes later by the check's time (typically 1-4 s on the 27B,
  at most 12 s) although the text is already on screen; and it uses one of the two
  llama.cpp slots with a prompt unlike the conversation's: the audit's finding on
  cold caches applies, the NEXT turn of the conversation may find its prefix evicted.
  Phase 1 measures it instead of assuming it (see below).
- Scope: every client except voice, including WhatsApp/channels, agents and ERI
  Message-style text turns. `on` appends the note to ALL of them (no per-client
  filter exists; `channel.verify` overrides per turn, used by the eval).

### 698.2 What was added

- `meta.trace.verify` (internal, never public): `mode`, `ok`, `error`, `ms`,
  `input_chars`, token counts, `n_issues` and `kinds`, a list from the CLOSED set
  `arithmetic | label | quote | missing | other` (`verify.kind_of`, a keyword guess on the
  issue). The TEXT of an issue is never stored (decision of the owner, 2026-11-27: it quotes
  values from the person's documents): not in the trace, not in logs, not in telemetry.
- One log line per check: `verify: mode= ok= issues=<n> ms= error=` (counts only).
- `telemetry.summarize` figures gain `verify: {checked, flagged, errors, kinds, flagged_turn_ids, ms_p50, ms_p90}`
  (`null` when no turn ran it). Old traces read as before.
- Tests `tests/test_verify_shadow.py`: parsing of the mode and `off` as default,
  nothing streamed or stored in `shadow`, unreadable and `ok` replies, a failing check
  never fails the turn, `off` makes no call, the stored trace row, the telemetry
  figures.

### 698.3 Rollout plan

Phase 0 (now): `VERIFY_ANSWERS=0`. Nothing to do.

Phase 1, `shadow`, about 7 days with normal use (needs at least ~40 checked turns;
extend until reached): set `VERIFY_ANSWERS=shadow` in the compose environment of
brain-assist, restart. Watch:
1. Trigger and flag rate: `checked / turns with tools`, `flagged / checked` (the figures
   in `telemetry.summarize`, or the `verify:` log lines).
2. Precision, WITHOUT issue text: take `flagged_turn_ids` (and the `kinds` split) and open
   each flagged turn by hand in the conversation history: read the answer and its
   tool results, and decide whether the answer really had a wrong value or label (the
   check does not say which; the kind says where to look). A flag is right when you find one.
3. Cost on the turn: `ms_p50` / `ms_p90` of the check, and `turn_ms` p50/p90 of
   checked turns against the week before.
4. Cache side effect: `step1_cache_ratio` of the turn FOLLOWING a checked turn, against
   turns following an unchecked one (same surface). If it drops clearly, set
   `VERIFY_MODEL` to an alias that does not share the chat's slots, or stop here.
5. Errors: `errors / checked`.

Exit criteria, ALL needed to go to phase 2: precision at least 70% on at least 10
flags (fewer than 10 flags: review them all and decide by hand; zero flags in a week is
a pass for safety but says nothing about usefulness: run
`python -m assist.eval verify-bench RUN_ID` on a saved eval run and require it to catch its planted errors);
`errors` under 5%; check `ms_p90` under 8 s; no clear fall of the next turn's cache
ratio. Failing any of them: stay in `shadow` or go back to `0` and write down why.

Phase 2, `on`: `VERIFY_ANSWERS=1`. First week with the person watching: a note
appears after the answer («Verifica automatica»). Keep measuring items 1-5. Rollback:
set `0` (immediate, no data to migrate). Known limit to decide BEFORE phase 2: `on`
applies to every text client (see scope above). If the note must not appear on
WhatsApp or in agents, add a per-client filter first (not done here).

Not done on purpose: any switch-on, a per-client filter, running the check outside the
turn (it would lose the outcome in the stored trace), asking the model for a rewritten
answer instead of a note.
