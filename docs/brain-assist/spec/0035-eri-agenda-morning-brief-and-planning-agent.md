## 35. ERI Agenda — morning brief and planning agent (2026-10-12, branch `feat/eri-agenda`)

ERI Agenda plans the day and the week: the morning brief (a push notification
plus the full text in a conversation) and a packaged agent («ERI Agenda», 📅)
that finds free slots, creates or moves events with confirmation, manages
tasks, prepares meetings and, on request, recaps the day. Each person works on
their own calendar, tasks, mail and Mealie; nothing is shared between users.

### 35.1 The brief reuses the briefing job

There is no new scheduler. The brief is the existing `briefing` job (§7.4,
host cron every 15 min between 06:00 and 11:00, `briefing_time` and
`briefing_enabled` per person). `jobs._briefing_for` now:

1. reads the person's ERI Agenda preferences (§35.2) and skips the days they
   did not choose (`skipped: "not on sabato"`, scheduled mode only);
2. collects the facts of the sections they keep: `/v1/today` (events, tasks,
   birthdays and Monica reminders), weather, sleep, plus the new sections of
   `assist/agenda/brief.py`:
   - `work`: today's events from the phone's work calendar (§35.3);
   - `dinner`: tonight's dinner from the person's Mealie menu (ERI Chef
     operation `menu`, per-person connector, read-only);
   - `shopping`: how many items the Mealie shopping list holds (`lista_spesa`);
   - `mail`: important mail since yesterday (`mail_triage` heuristics), only
     when the person has a mail connector.
   A section without its source (no Mealie, no mail) is left out; a source
   that fails never blocks the brief (10 s timeout each, 30 s for mail).
3. writes the SHORT text for the notification with one LLM call and no tools
   (at most 8 lines; a text built from the facts if the LLM fails);
4. renders the FULL brief from the facts (Markdown, no LLM) and appends it to
   the person's «ERI Agenda» conversation (`channel` `agenda`, `channel_key`
   `agenda:brief`, category `chat`, created on first use and bound to the
   «ERI Agenda» agent when it exists, so a reply runs the agent);
5. notifies (`briefing`, title «Buongiorno — martedì 13 ottobre») with the deep
   link `brain://chat/<conversation>`: the notification belongs to ERI Chat
   (§26) and is expandable (BigTextStyle in both apps). Without the
   conversation (history unavailable) the link stays `brain://today`.

`dry_run` (job body) and the preview endpoint send, post and consume nothing.

### 35.2 Preferences — `/v1/agenda/prefs`

`GET`/`PUT /v1/agenda/prefs` (the caller's own; a service token `all` → 403):

| Field | Meaning |
|---|---|
| `enabled`, `time` | the same `briefing_enabled` / `briefing_time` as `/v1/app/notify/prefs`; `time` must be inside the job's window (`window`: 06:00–11:00) |
| `days` | weekdays, 0 = Monday … 6 = Sunday, or `all` / `weekdays` / `weekend` (default all) |
| `sections` | subset of `events, work, tasks, weather, dinner, shopping, mail, reminders, sleep` (default all) |
| `phone_calendar` | the person lets the app upload the phone's work-calendar events for the brief (default off; turning it off forgets any upload) |

The response adds `all_sections`, `window`, `conversation_id` (the brief's
conversation), `phone` (§35.3 status) and `phone_ttl_s`. Stored in the notify
preferences file, block `agenda` (`notify.user_section`).

`POST /v1/agenda/brief {send}`: `false` = preview `{text, full, facts}` (nothing
sent or consumed); `true` = compose and deliver now (at most once a minute,
429 otherwise).

`GET /v1/agenda/tonight` → `{date, dinner}`: tonight’s dinner from the
caller’s own ERI Chef menu (one read-only connector call, no model), for
the ERI Chat «Oggi» home-screen widget. `dinner` is `null` without a chef
connector (or when it fails), `""` when nothing is planned. Person tokens only.

Web: Chat tab → account menu → «ERI Agenda» (`openAgendaPanel`, nginx allows
`/assist/v1/agenda/(prefs|brief|phone-events)`). Android: Profiles → «ERI
Agenda» (phone calendars are chosen only there).

### 35.3 The phone's work calendar — privacy

A work calendar (Exchange, Outlook, Google Workspace) often exists only on the
phone, synced by Android. The server never holds it, except for one short-lived
summary for the brief:

- **Opt-in, twice.** READ_CALENDAR is asked in the app only when the person
  turns the feature on, after a one-line explanation; they tick which phone
  calendars count (e.g. only «Lavoro»). The selection stays on the phone.
  The server also refuses uploads unless `phone_calendar` is on (409).
- **Live path.** In a conversation with the app connected, the model reads
  the phone with the device tool `calendar_events` (now limited to the ticked
  calendars when a selection exists). Only that tool result reaches the server,
  as any tool result of the turn.
- **Brief path.** No session is open at 07:00, so the app (WorkManager, about
  30 min before `time`, on the chosen days) reads today's and tomorrow's events
  of the ticked calendars and posts a MINIMAL payload to
  `POST /v1/agenda/phone-events {events:[{title,start,end,all_day,location,calendar}], calendars, ttl_s}`.
  The server whitelists and clips those fields (anything else — description,
  attendees, links — is dropped before storage), keeps them **in memory only**
  (never on disk, never in ERI Brain, never logged) for at most
  `AGENDA_PHONE_TTL_S` (default 12 h), and **drops them as soon as the brief
  that used them is composed**. They then exist only as lines of that brief
  (the notification and the «ERI Agenda» conversation, i.e. the person's own
  history). A restart loses them: the brief says the work calendar was not
  received.
- `GET /v1/agenda/phone-events` returns only `{present, count, calendars,
  received_at, expires_at}` — never the events; `DELETE` forgets them now.

Why not store them: the work calendar belongs to the employer's system; the
ERI Brain does not need a copy to plan the day, and a copy would have to be
kept in sync, secured and deleted. The live tool covers interactive use.

### 35.4 Agenda tools (built in, `assist/tools/agenda.py`)

Appended to `CANONICAL` (offered to ERI too; the prefix changes once):

| Tool | What |
|---|---|
| `calendar_free` | free slots of at least `min_minutes` between `day_start` and `day_end` over up to 14 days; `busy` adds intervals (the phone's work events read with `calendar_events`); all-day events do not block |
| `calendar_add` | new event in the caller's calendar (mem0-api `POST /v1/calendar/events`), **two steps**: a draft (and a Yes/No card), then `confirm_id` in a LATER turn whose user message is an explicit «sì» (`mail_rules.is_confirmation`); a draft is single-use and lives 10 min |
| `calendar_move` | finds the event by part of its title on its current `date`, keeps the duration when only `start` changes, same two steps (`PATCH /v1/calendar/events/{uid}`); a recurring event changes for the whole series |
| `task_update` | complete (`done`), reschedule (`due_date`) or rename a task of the caller's own store (§36) |
| `agenda_brief` | the day's brief as text, on demand (no notification, phone upload untouched) |

### 35.5 The agent

Preset `brain-assist/presets/eri-agenda.json` (name, 📅, colour, Italian
instructions < 8000 chars, 8 starters, `visibility: everyone`). Tools: the
agenda tools, `calendar_list`, tasks, weather, `ask_brain`, `remember`,
`journal_note`, `contact_info`, `ask_user`, the read-only mail tools
(patterns, so a person without mail can still use the agent), the read-only
ERI Chef operations `menu` and `lista_spesa`, and the phone tools
`calendar_events` and `calendar_create`. No `mail_send`, no Mealie writes, no
house or server actions. `brain-assist/scripts/register_agenda.py` creates or
updates it (dry run by default; run with the administrator's app token).
Tests: `tests/test_agenda_agent.py`, `tests/test_agenda.py`.

### 35.6 Limits

- The brief time is bounded by the host cron window (06:00–11:00).
- WorkManager timing is best effort: under Doze the upload may come late; if it
  arrives after the brief it is simply unused and expires.
- Mail «important» is the triage heuristic (plus one LLM call for the
  undecided ones).
- `calendar_move` cannot move a single occurrence of a recurring event.

