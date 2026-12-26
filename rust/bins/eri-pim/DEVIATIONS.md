# eri-pim: accepted differences from the routes it replaces

`/v1/crm/*` of `eri-brain-api` (the oracle) against `eri-pim` (the native service). `tests/golden_http.rs` replays the golden
steps of `shared/pim-golden` over HTTP and pins each deviation below; a step that is not listed here must match.

| What | Oracle | `eri-pim` | Why |
|---|---|---|---|
| Another person's contact (`user_id` of another scope) | one shared fake upstream: contact 1 is visible, sensitive notes hidden | `404 contact not found` | contacts are per scope; nothing of another person is reachable (step `crm_get_sensitive_other_scope`) |
| Who may see sensitive notes | the owner configured in `brain-api` | the person themself, in the personal space, when they ask | the same rule generalised to every person |
| Birthday without a year | skipped (`birthdate` shorter than a date) | listed with `birthdate: null`, `age: null` | a birthday is a birthday; the card may carry `--MMDD` |
| `information.gender` | the upstream's value | the constant `"Unknown"` | ERI keeps no gender; kept for clients that read the key |
| Relationship line `contact.complete_name` | the related person's name | `First Last` without the nickname | the line names the person, not how they are called |
| Age in the contact detail | the upstream's | whole years on the service's date (a birthday counts on its day) | no clock of the upstream; `birthdays-today` keeps the plain year difference of the oracle |
| Reminder `next_expected_date` | stored by the upstream | computed on read from the first date and the frequency, on or after today (a one-time reminder is its own date) | no background job advances it |
| Error body | the framework's `{"detail": ...}` | the same shape; status and `detail` text are kept | |
| Caller identity | the signed actor of `brain-api` | the same: `eri-actorsig` (phase 5); no signature, no answer | the port still must not be published: the query and the body are not signed |
| Shared scopes (`family`) | readable by the members | readable by the members (scopes of the signed actor, the writable ones) | a read-only grant does not open a live service, as in the guard |
| A work space and no `user_id` | the space's scope | the caller's own scope | the adapters always send the `user_id` they resolved, so a route reached through them keeps the oracle's answer |
| A recurring series with `COUNT` | not applicable (the oracle expands nothing) | stored with `unbounded = true` in the index (its end needs the expansion engine) | recurrence expansion is the calendar phase |

## `/v1/calendar` (phase 3)

Replayed by `tests/golden_calendar.rs`; each row is pinned there.

| What | Oracle | `eri-pim` | Why |
|---|---|---|---|
| A calendar whose CalDAV server fails (`Broken`) | listed, with `writable: null`; its failure is in `calendar_errors` | does not exist: no `calendar_errors`, no `null` writable | the calendars are in the database, not behind a remote server that can fail |
| A generated UID | the double's `gen-1` | a fresh `urn:uuid:` | the oracle's counter is a test double |
| An injected write failure (`cal_create_other_failure`) | 502 `calendar.write_failed` | not replayable | the oracle injected an error of its CalDAV library; the 502 path exists but cannot be provoked from outside |
| A UTC event, and an event written by the API | shown as stored (`+00:00`) | shown in the service zone (`ERI_PIM_TZ`); a `TZID` event in its own zone; a floating one without offset | one display rule for the consumers; the instant is the same |
| The derived birthday calendar | none (its own, stored feed) | "Birthdays (from contacts)", read-only, listed only when someone has a birthday on a card | ONE birthday source: the card |
| An unknown or unwritable calendar name when creating | 404 / 409 | the same codes; the derived calendar is a 404 (it is not stored) | |
| Detail text of the 503 | names the old server | `calendar not configured for profile '<scope>'` | |
| `special_date` rows and yearly reminders | (reminders were the CRM's) | never events | a birthday is never listed twice |
| A write that races a device | last writer wins silently (the oracle's upstream took a plain write) | the edit is made from the object as read and written with its ETag; a clash is made again once from the new object, a second clash is `409 calendar.conflict` (events) / `409 crm.conflict` (contacts) | a phone's edit must never be lost without a word |
| A yearly reminder on the day of a card's birthday | listed by `/v1/crm/reminders` | not listed there (the birthday list has it, from the card) | one birthday source: the app merges both lists on one screen |
| A time zone the server cannot resolve | the CalDAV server's own rules | an IANA name, an IANA name behind a path prefix and a Windows name (CLDR table) are resolved; anything else is read from the object's own `VTIMEZONE` (yearly rules or a fixed offset); a rule that is not understood is read as UTC and flagged in the index| an unknown zone with no mapping is an hour or two off in `time-range` matching and in the Brain's lists until the fallback from the object's own rules is written |
| A rule that would stall a query (`FREQ=SECONDLY`, a fine rule decades before the window) | n/a | the object answers with its first occurrence only | a device could otherwise make every query that touches the object walk millions of steps |

## The task backend (`brain-assist/assist/tasks/caldav.py`) against CalDAV `VTODO` here

Replayed by `shared/pim-golden/dav/brain-task-backend.json` (request bodies copied from the backend; reconstructed sequence).

| What | Other server | `eri-pim` |
|---|---|---|
| Shared lists through the other server's own sharing extension (`share`, `invite`, `owner-principal` properties in its namespace) | supported | **not supported**: unknown properties (404 propstat); sharing is an ACL between ERI users. Run the backend with its `sharing` capability off |
| Who changed a to-do (the activity API) | supported | **not supported**: attribution is the change log's `changed_by` (not exposed over DAV). Run the backend with `attribution` off |
| A truncated `sync-collection` (`507` with a token) | n/a (small lists) | the backend reads 403, 409, 412 and 507 with a token as "the token is invalid" and starts over: a list longer than the page (1000) would restart. Raise the page for task lists or teach the backend to follow a `507`: an item for the adapter phase |

## Hardening (phase 7)

| What | Oracle / RFC | `eri-pim` | Why |
|---|---|---|---|
| The cursor inside a continuation token (`urn:eri-pim:<id>:<seq>:<last href>`) | a token is opaque and the server only accepts what it issued | the sequence part is checked against the floor and the head; the cursor part is not authenticated, a made-up one lists what follows that position | it is compared as text and never used as a path; the worst case is a partial first sync of a collection the caller can already read. Pinned in `tests/hardening.rs` |
| A bare `address-data` (no `version`) in a REPORT | RFC 6352 (10.4, believed: re-read the text before changing it) gives the version a default of 3.0 | the card as stored (3.0 or 4.0) | converting makes the ETag stop describing the bytes served; the explicit `version="3.0"` request IS converted. A per-account choice is the design (`eri-pim-dav-devices.md`, section 5) |
| The same bytes PUT again | RFC 4918 does not say | 204 and the same ETag, with no change-log entry and no token move | a device that re-uploads must not make every other device download again |
