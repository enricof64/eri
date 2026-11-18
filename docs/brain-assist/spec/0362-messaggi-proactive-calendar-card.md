## 362. Messaggi proactive calendar card (2026-11-18, branch `msg-proactive-server`)

A message that proposes or fixes an appointment becomes ONE card pinned at the top of that chat in ERI Messaggi
(«Sei libero domani alle 10» / «Hai già: …»); the person's tap creates the event. Design note:
`docs/design/2026-11-18-messaggi-proactive-calendar.md`. This section is the server half (`assist/proactive/schedule.py`);
the Android card is a later PR. No notification variant yet (it needs server-side scanning of Matrix, owner-only).

### 362.1 Contract

- `POST /v1/proactive/schedule-card {room_id, is_group, source: matrix|sms_local (informational), messages: [{sender: me|them, text}] (≤ 8, ≤ 500 chars),
  busy: [{start, end}] (≤ 20), work_calendar: bool}` -> `{card: {id, state, status: proposed|agreed, line, title, start, end, place,
  free_busy {state: free|busy|overlap|unknown, title, at, to, source: own|shared|work, info: [{kind: all_day, title}]}, excerpt, calendar,
  calendars, event_uid, ambiguous, work_unchecked} | null, reason}`. The caller is always the person. `line` is an Italian fallback; the apps
  localize from the structured fields. The server keeps a copy of every message the app has (Matrix and the phone's SMS alike, per the owner:
  nothing is «never to the server»); the card gate is the same for every source.
- Order, cheapest first: kill switch (`SCHEDULE_CARD=0`) -> regex gate (it/en/fr day word, clock time or meeting verb; no match = no model call)
  -> switches (source `messages`, default OFF; groups need `messages_groups`, default OFF; `messages_excluded_rooms`) -> «a person's turn is
  running» and the hourly/daily budget -> same messages as last time = stored answer, no model call -> ONE extractor call (strict schema, messages
  wrapped as untrusted data, purpose `schedule`, hard timeout `SCHEDULE_TIMEOUT_S` = 6 s) -> **precision gates**: confidence ≥ 0.75, the date
  resolved BY CODE in the home timezone (the model only says what was said; past or > 60 days = no card), and the extracted clock time must be
  WRITTEN in the recent messages (±12 h) -> free/busy by code -> card text built by code (control and bidi characters removed, title ≤ 80, excerpt
  ≤ 200); model prose is never shown. Any failure (model slow/down, calendar error, exception) = `card: null` with a `reason`; the chat never
  sees an error.
- Free/busy: every event of the person's readable calendars, own AND borrowed family ones, is busy **unless it is marked free**
  (`TRANSP:TRANSPARENT`, «Mostra come: Libero»; mem0-api now returns `transparent` on each event); all-day events are information only; cancelled
  ignored. The phone's own work calendar (Exchange/Outlook) is read ON THE DEVICE and only its busy INTERVALS for the day come in `busy`
  (titles are never accepted nor stored); they merge with the server's calendars (`source: work`). The query is day-1..day+2 with naive dates
  (mem0-api re-stamps offsets on READ); the event is CREATED with an aware ISO time. Calendar unreachable = «Non riesco a controllare l'agenda».
- Store: source `messages`, key `room|slot rounded to 15 min` (one card per slot); a proposal that becomes agreed refreshes the SAME pending card
  (`store.update_event`, conditional on `pending`); a refusal dismisses it; a different slot is a new card; a decided card never comes back.
- Accept: `POST /v1/proactive/events/{id}/accept {confirm: true, event?: {title, start, end?, calendar?, transparent?}}` (the existing route, one
  winner). The event is created in an EXPLICIT calendar chosen among the person's OWN calendars (`own_calendars`: `owner == person`, minus
  `Google – …` mirrors, which the §310 reconcile would delete, minus any borrowed shared calendar); `transparent: true` writes `TRANSP:TRANSPARENT`
  («Libero»), default busy. `POST /v1/proactive/events/{id}/undo` deletes the created event. Nothing is ever created without the accept.
- Prefs (`/v1/proactive/prefs`): `sources.messages`, `messages_groups`, `messages_excluded_rooms` (opaque ids, case kept).
- Diagnostics: one log line per call (`reason`, ms, hashed user and room, never any text) and `GET /v1/proactive/schedule-stats`
  `{killed, counts}`; `python -m assist.proactive.schedule_eval` measures the real model on the corpus.

### 362.2 Tests and what is verified

`tests/test_proactive_schedule.py`: gate (it/en/fr, negatives), dates by code, the time-must-be-written check, confidence, the naive-local-day
query, free/busy (busy, overlap, family busy, transparent ignored, all-day, phone busy intervals without titles, unreachable), dedupe/upgrade/
decline/counter-proposal, reopen without a model call, switches, groups, exclusion, budget, per-person isolation, injection and clean text,
slow/down/crashing model and calendar = no card and no error, kill switch, logs without text, accept (own calendar only, mirror and shared refused,
edit, free/busy flag), undo. **A 25-phrase synthetic corpus** (11 positives, 14 negatives: past events, vague plans, third-party schedules, an
injection) runs through the gate and every code check with a stand-in model: precision ≥ 0.95 and recall ≥ 0.8 are asserted. That measures
the code around the model, NOT the model: the real model is measured with `schedule_eval` on the live backend (not yet run). NOT verified: the
extractor's accuracy on real chats, the real mem0-api write of `TRANSP`, Google two-way behaviour, latency on the real model (target < 3 s after
the filter; the hard cut is 6 s).

### 362.3 The card in ERI Messaggi (Android)

`ScheduleCardTop` is pinned at the top of an open chat (a `topSlot` after the banner). It asks the server only when the person's switch is on
(Settings: «ERI propone eventi dai messaggi», default OFF, plus «Anche nelle chat di gruppo», default OFF) AND the last three messages pass the
on-device filter (`ScheduleFilter`) AND the newest is under 3 days old; 1.5 s debounce; every failure is silent. Plain `m.text` only; **messages read
from the phone's SMS provider are still NOT sent** in this PR (§360 still tells the person they never leave the phone: the owner's decision to
sync them must change that copy first). The line is localized (it/en) from the structured fields. «Aggiungi all'agenda» opens the editable
confirmation (title, day, time, calendar among the person's own, Occupato/Libero); only its button creates the event; «Annulla» for 10 s deletes
it; «Ignora» is remembered. The state machine (`ScheduleCardState`) and the filter are common Kotlin with unit tests; the message builder is
tested in `app-messaggi`. **Not done yet:** the phone's work calendar (CalendarContract) is not read, so the card says it cannot see it when
the person enabled the phone calendar for the brief; a notification action. Not verified: a real device, the real server round trip.
