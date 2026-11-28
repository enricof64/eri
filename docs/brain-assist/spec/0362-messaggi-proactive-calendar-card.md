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

### 362.4 A refused create says why; the card closes or stays coherent (2026-11-28, branch `feat/msg-agenda`)

Report: after «Aggiungi» the card showed «Impossibile aggiungerlo. Riprova.» and stayed; the calendar offered was a work one.
What the code did: the chosen calendar only had to be one of the person's own (`own_calendars`: owner = the person, no Google mirror),
and `owner` is the owner of the *credentials*, so a read-only share or an ICS subscription under the same DAV home passed. Its PUT is
refused (403/405); python-caldav raised, mem0-api answered a bare HTTP 500, brain-assist turned it into `502 upstream HTTP 500`, and the app
showed a fixed string while `state.error` was never read. The calendar in the confirmation was simply the first of the list. (That a
calendar was read-only is a hypothesis built from the code; it has not been confirmed on the real server.)

- mem0-api `POST /v1/calendar/events`: a refused write is `409` + `X-Error-Code: calendar.read_only` (the 403/405/`AuthorizationError`
  family), any other write failure `502` + `calendar.write_failed`. Never a bare 500.
- brain-assist `brain._req` keeps its messages (`calendar_linked` compares them) and adds `ApiError.upstream_code` = mem0-api's
  `X-Error-Code`. `accept` maps it: `409 proactive.calendar_read_only`, `409 proactive.calendar_gone`, `504 proactive.calendar_timeout`,
  `502 proactive.calendar_failed`. Any other exception is `500 proactive.failed`; in every failure the proposal goes back to **`pending`**
  (before, only an `ApiError` did: a crash left it `running`, and every retry and dismiss was `409 proactive.already`).
- App: on failure the confirmation **stays open** with the reason in words (it/en by code, the calendar named), edits kept; the calendar
  that was refused is greyed «(sola lettura)» in its menu and cannot be re-submitted. «Annulla» leaves the card with the same reason.
  `proactive.already` (e.g. a slow create that did succeed) closes the card for good. «Ignora» is also remembered for the process, so a
  failed server dismiss does not bring the card back on reopening. After a success the card shows «Aggiunto» + «Annulla» for 10 s and
  closes; the server never proposes a decided card again (tests pin both).
- Not done here: telling read-only calendars apart in advance (PR 2), the remembered calendar, the place field.

### 362.5 Writable calendars in advance, a calendar that reads as a control, the last choice remembered (2026-11-28)

- mem0-api `GET /v1/calendar/calendars` adds `writable` (`true` | `false` | `null` = the server did not say) and `read_only_reason`
  (`subscribed` for an ICS feed, `read_only` for a share without write rights). One extra best-effort PROPFIND per agenda asks
  `resourcetype` + `current-user-privilege-set` (RFC 3744); any failure of that probe is «unknown», never an error of the listing.
  The enumeration shared with the ingest is untouched. `null` is treated as writable everywhere (fail open, as before).
- brain-assist: `schedule.calendar_options(uid)` = the person's own calendars with `{name, writable, reason}`; the card carries
  `calendars` (writable names only: an older app keeps working) and `calendar_options` (all, so the new app can show the others greyed with
  the reason). `accept` into a calendar known to be read-only is `409 proactive.calendar_read_only` BEFORE any write. The stored card's
  calendars are recomputed on every reopening (`_refresh`).
- Default calendar: this chat's last choice, else the person's last choice, else the first writable (never the first of the list):
  server-side cursors `schedcal:<room hash>` / `schedcal:any`, set when an event is created, so every device sees the same default.
- App: the calendar is a labelled outlined button with a caret; date and time are outlined buttons too; read-only calendars are listed,
  disabled, with «(sola lettura)» / «(sottoscrizione, sola lettura)». «Mostra come» is two chips, **Occupato** (default) and **Libero**
  (before: a bare switch under a label that named its current state, which read as disabled).
- Not verified: the real Nextcloud answer for a subscription or a read-only share (parsed from the RFC 3744 shapes in a test, not from the server).

### 362.6 «Completa con ERI» and the event's place (2026-11-28)

The confirmation gets two fields, **Luogo** (the event's `LOCATION`, prefilled from the place the extractor read in the
messages) and **Note** (its `DESCRIPTION`, above the «Aggiunto da ERI Messaggi» line), both editable, and a button
**Completa con ERI** that fills them from a place NAME.

- `POST /v1/proactive/events/{id}/enrich {query}` (the person's own, still-pending proposal; `409 proactive.already`
  otherwise; ≤ 10 lookups per person per minute, `429 proactive.rate`) -> `{candidates: [{place, notes, label}]}`, up to 3.
  One read-only OpenStreetMap lookup (Nominatim `/search` with address details and extra tags, the client already used by
  `nearby_places`: fixed base URL, own User-Agent, 1.1 s pacing). `place` = «Name, Street no, Postcode City»; `notes` = public
  `phone`, `website` (http/https only), `opening_hours` and the OpenStreetMap link, when the map has them. **No model, no agent
  loop, nothing written, nothing created**: the text is external, cleaned (control and bidi characters out, clipped, a phone reduced
  to phone characters) and only ever lands in the person's editable fields, never in a prompt. Service off or slow = `[]`.
- Privacy: the text in the Luogo field (or the title when it is empty) goes to the OpenStreetMap service **only when the person
  taps the button**; the confirmation says so under the button. `NOMINATIM_URL` can point to a self-hosted instance (empty = off).
- `accept` takes `event.place` / `event.notes` (absent = what the card extracted, as before) and writes them as the event's
  location and description; mem0-api and CalDAV already carried `location` / `description`.
- App: the suggestion fills Luogo (replacing it) and Note (replacing an empty field or the previous suggestion; the person's own
  notes are kept and the suggestion is appended); the other candidates are offered as «Altro risultato: …». The only way an event is
  created is still the «Aggiungi» tap.
- **Not built, by design: «aggiungi in automatico».** A future per-person switch (default OFF, per chat or per sender, never in
  groups) would let a card whose slot is free and whose source says `agreed` create the event by itself, with the existing 10 s
  «Annulla». It would reuse `accept` with the card's own values, so it needs no new write path, but it changes the rule «the person
  always confirms», so it is the owner's decision, not a default. A calendar that is read-only or unknown, an overlap or an
  ambiguous time must always fall back to the confirmation.
- Not verified: the real Nominatim answer for a real venue; coverage of phone and website in OpenStreetMap varies, so «Note» is
  often empty and that is the honest result.

### 362.7 More cards in the chat: a registry of kinds, one card at a time (2026-11-28, branch `feat/msg-cards-a`)

The calendar card has siblings for what else a chat asks of the person. All follow the same rules as §362: ONE model call per check, only
after a cheap gate, inside the same hourly/daily budget and `SCHEDULE_TIMEOUT`-style hard cut (`CARD_TIMEOUT_S`, 6 s); the model only says what was
said, dates are resolved BY CODE, every extracted value must be WRITTEN in the recent messages; card text is built by code; any failure is
`card: null`; **nothing is written before the person's tap**, and the confirmation is editable.

- **Contract**: `POST /v1/proactive/message-card` takes the same body as `schedule-card` and answers `{card: {id, kind, state, line, fields{string: string},
  excerpt, calendar, calendars, calendar_options, event_uid, before, after} | null, reason}`. `kind` is `task | date` here (more kinds are added by the
  next PRs of this series through the `KINDS` registry in `assist/proactive/cards.py`). `fields` are the editable values. The app asks it only when the
  calendar card gave none (it waits 3 s after the chat changed and skips the call while the calendar card is on screen).
- **Accept**: `POST /v1/proactive/events/{id}/accept {confirm: true, card: {field: value}}` (the existing route; an action whose kind starts with `msg_`
  goes to `cards.accept`); **undo**: `POST /v1/proactive/events/{id}/undo`. Errors reuse §362.4: a refused calendar write is `proactive.calendar_read_only |
  _gone | _timeout | _failed`; a missing task store is `409 proactive.tasks_not_linked`; any failure puts the proposal back to `pending`.
- **Switch**: `messages_cards` (default OFF) next to the calendar card's, in the same settings card («Anche task, date e altri suggerimenti»); it needs the
  `messages` source on, honours `messages_groups` and the excluded rooms. Kill switch `MESSAGE_CARDS=0`.
- **Cost**: per-kind gates (`GATES`, accent-free, it/en/fr) decide which kinds the one model call may return (`schema(kinds)`: the enum lists only
  those); no gate = no call; same messages as last time = the stored answer (cursor `cardx:<room>`), no call.
- **Priority** (one card at a time): the calendar card first; among these, `move > date > task > contact > place`; the model picks one `kind` per call. The
  reply suggestion (later PR) is local to the phone and shows only when nothing else does.
- **Where tasks and reminders really live**: ERI Task on CalDAV behind the `TaskBackend` (SPEC §36: `assist/tasks`, `tasks.service`), per person, the
  store of the person's `tasks`/CalDAV/Nextcloud connector. Vikunja is only a legacy adapter of that backend and is not touched. A task card writes with
  `tasks.service.create_for(user, title, due=, notes=)` into the person's default list; its undo deletes that task through the backend.
- **Task** (`msg_task`): «ricordami di…», «mi mandi X entro venerdì?». Title ≥ 3 characters; an optional deadline (`day_ref` resolved by code, a claimed
  deadline that does not resolve = no card; a time only if it is written). Editable: title, due date (clearable), notes. Undo for 10 s.
- **Important date** (`msg_date`): birthdays, anniversaries, deadlines. The day must resolve and, when explicit, its number must be written in the
  chat; a birthday rolls to its next occurrence. Created as an ALL-DAY event, «Libero», on a writable calendar chosen as in §362.5 (read-only greyed,
  refused before any write, last choice remembered), `FREQ=YEARLY` when «Ogni anno» (the default for birthdays and anniversaries). mem0-api
  `POST /v1/calendar/events` takes a restricted `rrule` (`FREQ=YEARLY|MONTHLY|WEEKLY|DAILY` + `INTERVAL`/`COUNT`).
- Tests: `brain-assist/tests/test_proactive_cards.py` (gates, budget, switches, unresolvable or unwritten values, accept/undo, read-only calendar, no store,
  cached answer, injection, kill switch), `mem0-api/tests/test_calendar_transparent.py` (rrule), `core/model` `SuggestionCardTest`.
- Not verified: the real model's precision on these kinds (no corpus run yet), a real device, the real CalDAV write of an `RRULE`.

### 362.8 Contact and shared-place cards (2026-11-28, branch `feat/msg-cards-b`)

Two more kinds on the §362.7 registry. Same rules: gate, one budgeted call, values must be written in the chat, the person's tap writes.

- **Contact** (`msg_contact`): a phone number, e-mail, postal address or birthday shared in a chat. Gate (accent-free): a phone-like number
  (`+`/`00` prefix, or ≥ 9 digits that are not a date), an e-mail, or «indirizzo / address / adresse / il mio numero …». The extractor returns `name` (empty
  = the person of the chat; the request carries the chat's title as `room_name`, a number or a Matrix id is no name; in a group only a name written in the
  text counts), `phone`, `email`, `address`, `birthday` (`date:MM-DD` or `date:YYYY-MM-DD`). **Every value is dropped unless the chat wrote it** (phone digits
  as a substring of the chat's digits, the e-mail verbatim, the address' words, the birthday's day number); no value left = no card.
  The CRM is **Monica through mem0-api** (`/v1/crm/contacts`, `/v1/crm/notes`; verified in `mem0api/crm.py`, `brain.contacts`). On the tap: an existing
  contact with exactly that name gets ONE note («Telefono: …», «Email: …», «Indirizzo: …», «Compleanno: …», «aggiunto da ERI Messaggi») and **«Annulla» deletes
  that note**; with no such contact a new one is created (`first_name`, `last_name`, phone, e-mail, birthdate when it has a year; the rest in a note) and
  **cannot be undone from here** (`undoable: false`, the app shows no «Annulla»; Monica has no delete route in mem0-api). Two contacts with that name =
  `409 proactive.contact_ambiguous`, never a guess; the address book down = `409 proactive.crm_unavailable`. New: `brain.crm_create_contact | crm_add_note |
  crm_delete_note`. The chat's title goes to the person's own server only, like the messages.
- **Place** (`msg_place`): a street address or a map link shared in a chat. Gate: a street word + number (it/en/fr), or a maps link. The place must be written
  in the chat (its words). The card's primary button is **«Apri in mappe»** (`geo:0,0?q=…`, else an OpenStreetMap search link: no server, no write, no routing
  of our own: the maps app calculates the route); **«Salva il posto»** opens an editable confirmation (place, notes, and «Completa con ERI» = the §362.6
  lookup, which now also accepts a place card) and on the tap stores a Brain memory (`infer=false`, category `travel`, tags `luogo`, `eri-messaggi`);
  «Annulla» deletes that memory.
- `accept` answers with `undoable` in the action; the app shows «Annulla» only when it is true.
- Tests: `test_proactive_cards.py` (written-values checks, name rules, create vs note vs ambiguous vs CRM down, undo of the note only, bad edits, place
  memory + undo, enrich on a place card, gates), `SuggestionCardTest` (gates mirror, `undoable`).
- Not verified: Monica's real answer (search by name, note ids), the real memory write and delete ids, the real model's precision on phone/address extraction.

### 362.9 «Spostiamo a giovedì»: move an event that is already in the calendar (2026-11-28, branch `feat/msg-cards-c`)

Kind `move` (`msg_move`) on the §362.7 registry. Gate: a move verb (spostiamo, posticipiamo, anticipiamo, rimandiamo, facciamo invece, reschedule, move it,
décalons … it/en/fr). The extractor returns the NEW slot (`day_ref`, `time`) and, only if the chat says so, the OLD one (`old_day_ref`, `old_time`) plus 1-4 words
naming the appointment; the code does the rest:

- **Which event**: among the person's OWN, timed, non-cancelled events of the next 60 days, first the event that a card of THIS chat created (found by its
  `event_uid` in the chat's events: `store.room_events`), else the one whose title shares a word with the chat's name for it and whose old day/time match when
  given. **Exactly one candidate, or no card.** An event whose uid appears twice in the window (a recurring one, expanded) is never moved from a chat.
- **The new slot**: a day only keeps the time, a time only keeps the day, the length is kept; a day or time is accepted only if the chat WROTE it; it must
  differ from the old one and be in the future. Nothing said about where it moves = no card.
- The card shows **before and after** (`before`/`after`) and the new day and time are editable in the confirmation. **On the tap** (`accept`, edits `start`,
  `end`): the event's calendar must be one of the person's writable ones, else `409 proactive.calendar_read_only` BEFORE any write (§362.4/.5); the event must still
  be where the card saw it (`409 proactive.event_changed`) and still exist (`409 proactive.event_gone`); then `PATCH /v1/calendar/events/{uid}` with the new
  start/end. mem0-api's update now names a refused write like the create (`409 calendar.read_only`, else `502 calendar.write_failed`). **«Annulla» for 10 s**
  puts the old start and end back.
- Tests: the event by title and by chat, the ambiguous/recurring/wrong-old-slot/no-slot cases (no card), time-only, a time not written, read-only calendar, changed
  or deleted event, a refused write named, undo restores; mem0-api update error mapping.
- Not verified: the real model's reading of «spostiamo»; a real CalDAV update; how mem0-api answers an update of an expanded recurring instance (avoided by the rule above).

### 362.10 The reply suggestion: a question left unanswered (local, no model call)

When the newest text message of a 1:1 chat is the OTHER person's, ends with a question mark, is 30 minutes to 3 days old and nothing of the person's follows it,
a card says «Qualcuno aspetta la tua risposta. Vuoi una bozza?». It is decided **on the phone** from the chat already loaded (`unansweredQuestion`): no server call,
nothing leaves the phone, no cost. The button opens the screen's own «Bozza di risposta» panel and asks for the draft (`chat-draft-reply`, the existing path
that the header orb already offers); «Usa questa bozza» only fills the composer; **ERI never sends**. It is the humblest card: it shows only when neither the
calendar card nor another suggestion card is on screen, never in groups, and only when the §362.7 switch is on. «Ignora» is remembered per message for the
life of the process. `ReplyWithEriCard` (the old placeholder, no caller) is left alone.

### 362.11 Priority and the inventory of suggestions

One card at a time: calendar card (§362) > the server's pick among `move > date > task > contact > place` (§362.7) > the reply suggestion (§362.10). A card that
is on screen is never replaced by a newer one until it is closed (`onServer` ignores answers while confirming, creating or created). Kinds today:
calendar event · task · important date · contact · shared place · event move · reply draft; other ERI cards of the app (not chat cards): «Chi aspetta una
risposta» (chat list), «Riassumi», «Chiedi a ERI». Ideas not built: a recurring task from «ogni lunedì…», a payment due (needs a store for it), a shared file to
save to a project.
