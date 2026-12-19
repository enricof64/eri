## 951. Agenda foundation: offset-safe ranges, caller-chosen UID, calendars by (owner, name), a VEVENT writer and a pure availability engine (2026-12-19, branch `feat/agenda-foundation`)

**Implemented.** The agenda (SPEC §35, §362) is read and written well enough for «what is on my calendar» and «add this». A public
booking page (SPEC 952) needs more: a start time must be an instant, not a wall time; an event it creates must carry a UID it chose;
a calendar must be addressed by who owns it; and the question «which instants may a stranger pick» needs an engine that is not the
task planner's. This spec closes those gaps **without changing what the existing tools do**.

### 951.1 What was weak (read in the code)

| Weakness | Where | Effect |
|---|---|---|
| A range bound lost its offset | `eri-brain-api` `_calendar_events` did `fromisoformat(x).replace(tzinfo=local)` | `10:00+05:00` was searched as `10:00` in the container's zone; no error |
| An event could not be created with a chosen UID | `CalendarEventCreate` had no `uid` | a retry after a timeout duplicated the event; an `.ics` could not carry the stored UID |
| A calendar was identified by name only | `_cal_pick_calendar(user, name)` | two agendas with a calendar called «Work»: the first one silently won |
| `busy_of` ignores «Free» events | `agenda/slots.py` | fine for «free time for a task», wrong for anything that sells time |
| No VEVENT writer | only `tasks/vtodo.py` writes iCalendar | no download, no invitation file |
| No instant-based slot engine | `slots.free_slots` works on one local day and drops all-day events | cannot answer across zones and DST |

### 951.2 Changes

1. **Ranges keep their offset** (`eri-brain-api/brain_api/calendar.py`, `_cal_bound`). A bound with an offset or `Z` is used as given; a bound without
   one (a date, or a date-time) is read in the container's zone as before. No caller that sent naive values sees a difference.
2. **`uid` on create** (optional, `^[A-Za-z0-9@._-]{8,200}$`). It becomes the VEVENT UID and the write passes `no_overwrite`: a UID that already
   exists answers **409 `calendar.uid_exists`**, never an overwrite. `GET /v1/calendar/events/{uid}` returns one event (404
   `calendar.event_not_found`), so a caller that timed out can ask whether its write landed. No `uid`: the old behaviour.
3. **Calendars by (owner, name).** `CalendarEventCreate.calendar_owner` and `GET /v1/calendar/events?calendar_owner=` restrict the search to one agenda
   (`owner` is what `GET /v1/calendar/calendars` already returns). With an owner, a name that agenda lacks is a 404, not a landing on another agenda.
4. **The service credential acts for a person.** A test pins what booking relies on: the service token (scope `all`) with a `user_id` writes that person's
   agenda; a person's own token cannot write another person's, and neither can the dashboard shape (service token + a signed-in member). No permission is widened.
5. **`slots.busy_of(honor_transparent=False, all_day_blocks=False)`.** Two opt-ins: skip «Free» events, and let an all-day event block its whole local
   day(s). The defaults are the historical behaviour, so `calendar_free` is unchanged (switching it is a one-argument change if the owner wants it); the new
   availability engine does both always.
6. **`agenda/ics.py`** writes one VEVENT: CRLF, folded at 75 octets, escaped TEXT, control characters stripped, UTC times (or DATE for all-day), `SEQUENCE`,
   `STATUS`, `METHOD` PUBLISH/REQUEST/CANCEL (the last two need an organizer), http(s) `URL` only. It reuses the folding/escaping of `tasks/ical.py`, so a file parses back
   with the parser the task store trusts.
7. **`agenda/availability.py`** (pure, no I/O): `Rules` (weekly hours, replacement and extra hours per local day, duration, step, buffers, notice, horizon,
   per-day cap), `busy_intervals` (transparent never blocks; opaque all-day blocks whole local days; a floating event is read in the owner zone; calendars
   narrowed by `(owner, name)`), `available_starts`, `is_offered`.
   Wall times become instants once, with the schedule's zone: a time inside a spring-forward gap maps to the first real instant after it, an ambiguous time
   to its first occurrence, so a window across a change has its real length. The caller must fail closed when the calendar read failed: this module never
   sees an error.

### 951.3 Compatibility

Every new field and parameter is optional and defaults to today's behaviour. Deploy order: **eri-brain-api first.** An older eri-brain-api ignores `uid` and
`calendar_owner` silently (it creates the event under a random UID, in the first calendar); the booking feature (SPEC 952) compares the UID the API returns with
the one it sent and fails the booking, removing the stray event, rather than keep a booking it could not find again.

### 951.4 Tests

`eri-brain-api/tests/test_calendar_foundation.py` (offset kept, naive unchanged, UID passed and never overwritten, malformed UID refused, owner-pinned calendar,
the service credential and the negative rows) and `brain-assist/tests/test_agenda_foundation.py` (client parameters and credential, `busy_of`, `.ics` golden and
parse-back, injection and folding, availability across DST, midnight, buffers, notice, horizon, overrides, all-day, transparent, floating, `(owner, name)`).
Each new behaviour has a test that fails on the previous code.
