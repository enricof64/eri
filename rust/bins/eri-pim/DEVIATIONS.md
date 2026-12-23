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
| Caller identity | the signed actor of `brain-api` | placeholder headers `X-ERI-Person`, `X-ERI-Actor-Kind`, `X-ERI-Space` | `eri-actorsig` is not wired yet: **do not expose this port** |
| Shared scopes (`family`) | readable by the members | reachable only by a service caller | the placeholder identity has no group membership; the signed actor adds it |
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
