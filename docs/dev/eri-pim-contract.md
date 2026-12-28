# ERI PIM contract: what `/v1/crm` and `/v1/calendar` must keep giving

Status: contract of phase 0. The native PIM backend ([eri-pim.md](eri-pim.md)) replaces the external services behind
`brain-api`'s `/v1/crm/*` and `/v1/calendar/*`. Many consumers (the MCP tools, the assistant, the jobs, the dashboard, the
apps) depend on those routes, so **the routes do not change: only what stands behind them does.** The Python route code is the
**oracle**; `shared/pim-golden/` freezes what it answers on an invented dataset; the native backend must reproduce it.

## 1. Rules

- Same paths, same methods, same status codes, same `X-Error-Code` headers, same field names, types and ordering rules as the
  oracle, for every field in section 3. Fields the oracle passes through from the external service and that no consumer reads
  are **not** part of the contract (section 3 says which are).
- **Integer ids**: `contact_id`, `note_id`, `activity_id` and reminder ids are integers in paths and bodies and **stay equal**
  to the ids the callers already store (the phone caller index, brain-assist's fact state). The schema has `bigint` identities
  and the importer keeps the old ids.
- **Sensitive notes** (a fact note tagged `sensibile`, see `brain_core.crm_facts`) leave the API only to the owner of that book,
  in the personal space, when the caller asks with `include_sensitive=true`. Anything else gets no sensitive note, and
  `notes_error: true` means the notes read **failed** (an empty list then means "unknown", never "deleted").
- **A person's services** are authorised by the service guard (`identity._guard_service`: the person, their groups,
  administrators, service credentials; never a mere `reader` grant). The guard is outside this contract (it is covered by
  `shared/authz-golden`); the golden stubs it.
- **Writes drop the caches** that `crm.py` keeps (birthday and reminder lists), so a toggle shows at once.
- **The tag `notifica-compleanno`** is the switch of the birthday greetings; `birthdays-today` filters on it by default and
  on nothing when `tag=` is empty.
- **Scheduling is not a side effect of a write.** With the scheduling flag off (the default) creating, patching or deleting an
  event sends nothing and names attendees as data, exactly as before. With it on, only an event a person creates or edits through
  `/v1/calendar` or a device, after go-live, in a native calendar they organise, can invite, through the gate of
  [eri-pim.md](eri-pim.md) ("Scheduling and invitations (phase 6)"). The routes' request and answer shapes are only ever added to (guests: see "Guests and linked people" below), and the Brain's golden steps are unaffected.

## 2. Switches

| Switch | Values | Meaning |
|---|---|---|
| `CRM_BACKEND` | `external` (default), `pim` | where `/v1/crm/*` reads and writes |
| `CALENDAR_BACKEND` | `external` (default), `pim` | where `/v1/calendar/*` reads and writes |
| `PIM_ENABLED` / `brain_settings['pim.enabled']` | `0`/`false` (default) | the service and the schema are in use |

## 3. Routes, consumers, and the fields they read

Consumers verified in this PR (file:line on the current `main`); each reads **only** the fields listed.

### 3.1 `/v1/crm`

The phones do not call `brain-api`: the Android app (`ERI Brain`, `ContactsScreen`, the caller card) goes through
**brain-assist**, which relays these routes (`GET /v1/app/contacts` and `/v1/app/contacts/{id}`, `gateway.py:154,160`; notes,
`app_routes_brain.py:204`; birthdays and reminders, `app_routes_brain.py:211`; the caller index, `calls.py:458`). The app
decodes the relayed answers into `ContactSummary` (`apps/brain-android/core/model/src/commonMain/kotlin/io/github/enricof64/eri/shared/model/Sections.kt:291`), `ContactDetail`
(`Sections.kt:327`), `Birthday` and `Reminder` (`Rest.kt:311,321`); the **raw `contact` object is passed through** and read
by key (`complete_name`, `first_name`, `description`, `information.dates.birthdate.{date, is_year_unknown, age}`), which is why
the contract names those keys. Keys beyond the listed ones are best-effort (the MCP tool `get_contact` forwards the whole
`information` object to the model; nothing parses it).

| Route | Consumers | Fields read |
|---|---|---|
| `GET /contacts` (`query`, `limit`, `user_id`) | MCP `list_contacts` (`eri-brain-mcp/server.py:1149`); assistant `brain.contacts` (`brain-assist/assist/brain.py:380`) and tool `contact_info` (`tools/brain_tools.py:525`); dashboard `eri-brain-dashboard/js/tabs/crm.js:147` (list, search, sort) | `total`; per contact `id`, `name`, `complete_name`, `first_name`, `last_name`, `job`, `company`, `description`, `last_updated` |
| `GET /contacts/{id}` (`include_sensitive`) | MCP `get_contact` (`server.py:1163`); assistant `brain.contact` (`brain.py:398`), `_fmt_contact` (`brain_tools.py:486`); dashboard `crm.js:246` (`renderContact`) | `contact.{id, complete_name, first_name, last_name, nickname, description, is_dead, information.career.{job,company}, information.dates.birthdate.date, information.gender, information.relationships}`; `fields[].{type,label,value}`; `addresses[].{street,city,postal_code,province,country}`; `activities[].{id,summary,description,happened_at}` (newest first, at most 50); `notes[].{id,body,created_at,updated_at,fact}` (all, newest first; `fact = {fact_id,tags,source,date,manual,text}` when the body carries the marker); `notes_error`; `reminders[].{id,title,initial_date,next_expected_date,frequency_type}` (at most 50); `tags[]` (names) |
| `POST /contacts` | assistant `crm_create_contact` (`brain.py:385`), calls (`calls.py:1036`); dashboard `crm.js:706` | the created contact: `id`, `complete_name`, `first_name`, `last_name`, `nickname`, `description`, `information.*` as above |
| `PATCH /contacts/{id}` | dashboard `crm.js:701` | same shape as create (the merged contact) |
| `POST /notes`, `PATCH /notes/{id}`, `DELETE /notes/{id}` | MCP `add_contact_note` (`server.py:1189`); assistant (`brain.py:390,394,408`, `brain_app.py:222,230`); dashboard `crm.js:607` | `id`, `body`; patch: `id`, `body`, `fact_id`; delete: `deleted` |
| `POST /activities`, `DELETE /activities/{id}` | MCP `log_interaction` (`server.py:1176`); calls (`calls.py:898`, undo at `:1249`) | `id`, `summary`, `description`, `happened_at`; delete: `deleted` |
| `GET /phone-index` | calls (`calls.py:458`): the caller index kept on the phone | `entries[].{contact_id, name, phone, description, job, company, birthdate, tags}`, `total`; one entry per phone number |
| `GET /birthdays-today` (`tag`, `all`) | job `compleanni` (`jobs.py:174`); `brain_app.py:236`; the birthday-events reconcile (`brain_api/birthday_events.py`) | `date`, `tag`, `count`, `birthdays[].{id, name, first_name, nickname, birthdate, age, description, tags}`; with `all=1` every matching card with a birthday (not only today's) and each row also has `month`, `day`, `year` (null when the year is unknown) |
| `POST /contacts/{id}/birthday-notify` | dashboard `crm.js:577` | `contact_id`, `tag`, `enabled` |
| `POST /reminders`, `GET /reminders` (`days`) | MCP `create_reminder` (`server.py:1199`); dashboard `crm.js:644`; `brain_app.py:241` | create: `id`, `title`, `initial_date`, `frequency_type`; list: `days`, `count`, `reminders[].{id, title, next_expected_date, frequency_type, contact_id, contact_name}` sorted by date |

Errors: `503` when the person has no book (`CRM not configured for profile '<user>'`), `404 note not found` / `activity not
found`, `400` for a patch with nothing to change or an empty text, `403 sensitive note: owner in a personal context only`.

### 3.2 `/v1/calendar`

| Route | Consumers | Fields read |
|---|---|---|
| `GET /calendars` | assistant `calendar_calendars` (`brain.py:365`) and `calendar_linked` (`brain.py:354`); dashboard `eri-brain-dashboard/js/tabs/calendario.js:185` | `calendars[].{name, owner, writable, read_only_reason}`; `writable: null` = unknown, callers treat it as writable; a person with no calendar is `503`, never `[]` |
| `GET /events` (`start`, `end`, `calendar`, `calendar_owner`, `user_id`) | assistant `calendar_events` (`brain.py:310`; tools `calendar_list`/`calendar_free`, `gateway.py:151`, `offline_pack.py:108`, the agenda and booking code through them); dashboard `calendario.js:214` | `start`, `end`, `count`, `users[]`, `calendar_errors[]` (only when a calendar failed: the rest is still served), `events[].{uid, calendar, summary, start, end, all_day, location, description, transparent, owner}`; events of every readable agenda in one list, sorted by `start` |
| `GET /events/{uid}` | assistant `calendar_get` (`brain.py:328`) | one event, same fields; `404 calendar.event_not_found` |
| `POST /events` | assistant `calendar_create` (`brain.py:334`); dashboard `calendario.js:466` | the created event; `end` defaults to start + 1 h (all-day: + 1 day, exclusive); a caller-chosen `uid` that exists is `409 calendar.uid_exists`, never overwritten; read-only calendar `409 calendar.read_only`; any other refusal `502 calendar.write_failed`; unknown calendar `404 calendar.not_found` |
| `PATCH /events/{uid}` | assistant `calendar_update` (`brain.py:345`); dashboard `calendario.js:463` | the updated event; an empty string removes `location`/`description` |
| `DELETE /events/{uid}` | assistant `calendar_delete` (`brain.py:370`); dashboard `calendario.js:438` | `deleted`, `calendar` |

Served natively since phase 3 (`rust/bins/eri-pim/src/calapi.rs`), replayed by `rust/bins/eri-pim/tests/golden_calendar.rs`; the accepted differences are in `rust/bins/eri-pim/DEVIATIONS.md`. Task lists are CalDAV `VTODO` calendars (no `/v1` route). Birthdays come from ONE source, the card.

#### Guests and linked people (`POST` and `PATCH /events`, native calendar only)

New fields, all optional, all additive (an older client never sends them, a write without them is byte-for-byte what it was):

| Field | Meaning |
|---|---|
| `attendees: [{email, name?}]` | the guests. On `PATCH` the list **replaces** the guests (`[]` clears them, absent leaves them alone); a guest that stays keeps its answer (`PARTSTAT`). Addresses are lower-cased and checked: a line break, `;`, `:`, `,`, `"`, `\` or a second `@` is `422 calendar.bad_attendee` (it could forge a line), more than 200 is `422 calendar.too_many_attendees` |
| `linked_people: [{id, name?}]` | contacts the event is **about** ("lunch with Dora"): written as `X-ERI-LINKED-PERSON`, never as an `ATTENDEE`, **never a message**. The contact is looked up by `id` among the calendar owner's own contacts (`422 calendar.linked_person_unknown`, never skipped); the `name` of a request is ignored and the answer prints the card's. Replaces on `PATCH`, `[]` clears |
| `send_invitations: bool` | **the only way an invitation can leave.** Absent or `false`: every NEW guest is written *held* (`SCHEDULE-AGENT=CLIENT` plus the private `X-ERI-HELD=TRUE`), the scheduling gate sees nobody to message, and an edit informs nobody (previously invited guests included: a change is announced by sending it with the flag). `true`: the held guests are released and the gate decides as it always did (flag, go-live, an organizer hosted here, confirmed addresses, limits); each guest is invited at most once, the same request again sends nothing. Not a boolean: `422 calendar.bad_send_invitations` |
| `organizer: email` | the address invitations come from; the gate only sends for an organizer hosted on this server, and says `suppressed` otherwise |

The answer of a write echoes `send_invitations` and prints what happened: `invitations: {requested, remote_schedules, held, sent, dry_run, pending, suppressed, proposed, duplicate}`
(counts; an address is never in it). Events (list and single) carry `attendees: [{email, name, status, held}]` (`status` is the lower-cased
`PARTSTAT`; `held`: written but not invited yet) and `linked_people: [{id, name}]`.

On a calendar that **writes to a remote one** (an enabled sync link with direction `write` or `both`) the **remote server schedules and ERI never
duplicates it**: ERI's own gate is not asked, whatever the flag says (`invitations.remote_schedules: true`, `sent: 0`), and the link's own
`notify` policy decides what the remote does. A link that lets the remote notify (`notify: remote_schedules`) or pass guests through
(`invited: pass_through`) refuses new guests without the flag (`409 calendar.remote_would_invite`), because the remote would write to them
whatever ERI does. Imports, restores, rebuilds, replays and the first sync never invite: they do not go through this route and never ask the gate.

On the suite-server backend (`CALENDAR_BACKEND=external`) the Brain refuses all four fields (`422 calendar.guests_need_native`) instead of
dropping them: that server schedules by itself.

#### Free/busy, the repeat rule and editing one occurrence (`PATCH /events/{uid}`, native calendar only)

| Field | Meaning |
|---|---|
| `transparent: bool` | free (`true`) or busy (`false`, written as `TRANSP:OPAQUE`); absent leaves it alone |
| `rrule: string` | replaces the series' rule; `""` removes it (`409 calendar.series_has_overrides` while edited occurrences exist: they would be orphaned). The grammar is the editor's own: `FREQ=DAILY\|WEEKLY\|MONTHLY\|YEARLY`, then `INTERVAL` (1-99), `BYDAY` (weekly only), `COUNT` (1-999) or `UNTIL` (a date), each once, never `COUNT` and `UNTIL` together; anything else is `422 calendar.bad_rrule` (create is held to the same grammar) |
| `scope` | `all` (default): the whole series, the edited occurrences are kept. `this`: ONE occurrence, named by `recurrence_id`. `this_and_following` is `422 calendar.scope_unsupported` (it would split the series). Anything else `422 calendar.bad_scope` |
| `recurrence_id` | the identity of the occurrence, **as the list prints it**: an instant in UTC (`2027-03-08T09:00:00Z`), or a date for an all-day event. It is the *original* start: an occurrence that was moved keeps it. Required with `scope: "this"` (`422 calendar.recurrence_id_required`); no such occurrence is `404 calendar.occurrence_not_found`; a single event is `422 calendar.not_recurring` |

`scope: "this"` writes (or edits) an **override**: a component with the same `UID` and a `RECURRENCE-ID` written the way the series writes its start
(UTC, `TZID` or `VALUE=DATE`, so the occurrence never appears twice), made from the series' times, text and alarms and never its rule, guests or
links; edits to the same occurrence edit the same override. An occurrence has no rule, guests or links of its own (`422 calendar.scope_field`).
The series is not touched: a three-way sync treats the object as one unit and merges by component, so a phone that moves one occurrence
and a remote that edits the series do not clash (Google: the instance is patched by `originalStart`; Graph: the occurrence becomes an exception; CalDAV: the bytes go as they are).

Events (list and single) carry `recurring`, `rrule` (when the series has one) and, for every occurrence of a repeating event, `recurrence_id`.
`GET /calendars` carries `capabilities`: `{guests, series_scopes: ["all", "this"], occurrence_edit, update_fields}`. A client enables dragging one
occurrence only when it reads `occurrence_edit: true` there; the suite-server backend never sends it (it refuses these fields,
`422 calendar.series_edit_needs_native`).

Range bounds: a naive value (a date, or a date-time without offset) is read in the **container zone**; a value with an offset
or `Z` keeps it. `start`/`end` in answers are ISO 8601 with the offset the event carries (all-day: a bare date).

## 4. The golden files

`shared/pim-golden/`: `dataset.json` (invented: six people, notes with and without the fact marker, activities, reminders,
three agendas), `cases.json` (59 ordered steps over one evolving dataset), `expected.json` (generated), `gen.py`.

- **Produced by the Python oracle**: `gen.py` calls the real route functions of `eri-brain-api/brain_api/{crm,calendar}.py`
  against a fake of the external service and of the CalDAV side, and projects each answer on the field set of section 3
  (`PROJECTIONS` in `gen.py`).
- **Frozen**: `today` = 2026-12-23 (a step may override it), container zone `+01:00` (pinned), no network, the person-scope
  guard stubbed, the cache lives for the whole run.
- `python3 shared/pim-golden/gen.py --check` fails when the oracle no longer produces the committed file; the same check runs
  in CI as `eri-brain-api/tests/test_pim_golden.py` (it also proves that the generator restores everything it patches).
- The Rust port of the fact header (`eri_pim_core::facts`) is held to `facts-vectors.json`, generated from `crm_facts.py` (148 cases: parse, sensitivity, format, edit, broken headers, HTML, the 24-character tag cap, repeated `fonte=`).
- The privacy rules are steps, not prose: sensitive note hidden by default, shown to the owner only, hidden to another scope and
  to a work space, refused for patching in a work space, and the failed-notes read (`notes_error`).
- **How the native service is held to it** (done: `/v1/crm` in `rust/bins/eri-pim/tests/golden_http.rs`, `/v1/calendar` in `golden_calendar.rs`, deviations in `rust/bins/eri-pim/DEVIATIONS.md`; the adapters in `eri-brain-api/tests/test_pim_adapter.py`). The chain has two halves: `eri-pim` starts on the same dataset and answers `cases.json` over HTTP with what `expected.json` says; the real route functions of `brain-api`, with `CRM_BACKEND=pim` / `CALENDAR_BACKEND=pim`, replayed against a stand-in that answers each step with `expected.json`, hand the consumer exactly that answer (and call only `eri-pim`). The two halves meet at the file.
  Differences that are accepted go in a `DEVIATIONS.md` next to the service; anything else is a bug.

**Not covered** (and where it is): the expansion of recurrences (done by the server, not by the Python code: the golden gives a
series as its instances; the Rust core tests expansion on its own in P2); the iCalendar/vCard text (the corpus of
`rust/crates/eri-pim-core/tests/corpus/`); who may read whose agenda (`shared/authz-golden`); the DAV protocol (the P1a
interoperability suite).

## 5. The plain-file mirror contract

- Layout and rules: [eri-pim.md](eri-pim.md), "Plain-file mirror". The format version is `manifest.json`'s `format` (1).
- **Round trip**: for any tree, `rebuild(export(tree)) == tree` (hrefs, uids, **raw bytes** of every card and object,
  collection names, colours, component sets, sync tokens, and the Brain data). Tested in
  `rust/crates/eri-pim-core/tests/mirror.rs` through memory, a zip and a directory.
- **Damage is reported, never silent**: missing file, edited file (checksum differs), unparsable file, orphan file.
- **Freshness**: `export.lag_seconds` in the service's health, red above `ERI_PIM_EXPORT_MAX_LAG`.
- The combined files (`_all.vcf`, `_all.ics`) are conveniences for people; `rebuild` never reads them.
- **vCard 4.0 files, exact originals.** Each card file is a vCard 4.0. For a card the client wrote as 3.0, the file is the 4.0
  rendering (`VCard::to_v4`: TYPE and PREF, inline photo as a `data:` URI, group properties as `KIND`/`MEMBER`, the omit-year
  birthday as `--MMDD`) and the bytes the client sent are kept in `original/`; a 4.0 card is the stored bytes. `rebuild` reads
  the original, so etags and the byte-identical round trip survive; only if an original is gone does it use the rendering, and
  says so (`from_rendering`). A test proves that the rendering and the original say the same (names, numbers, e-mail addresses,
  birthday, photo, group, members) for every card of the corpus.
- **A committed sample**: `shared/pim-golden/mirror-sample/` is the export of the invented corpus; a Rust test keeps it equal
  to a fresh export, and `eri-brain-api/tests/test_pim_golden.py` opens its calendar files with an independent iCalendar parser.

## The assistant's own card (`POST /v1/pim/people/assistant-card`)

Not part of the frozen `/v1/crm` contract: a `/v1/pim` route for the assistant's card in a person's address book (find by marker
or by the assistant's number, adopt, rename, picture and markers only; never touches a field the person edited). Body
`{user_id, enabled, name, phone?, photo_b64?, voip?}`, answer `{action, contact_id, matched_by, kept}`. Details:
[SPEC 1005](../brain-assist/spec/1005-assistant-as-a-contact.md).
