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
| Calendar routes | `/v1/calendar/*` | not served yet | the calendar phase |
| Shared scopes (`family`) | readable by the members | reachable only by a service caller | the placeholder identity has no group membership; the signed actor adds it |
| A recurring series with `COUNT` | not applicable (the oracle expands nothing) | stored with `unbounded = true` in the index (its end needs the expansion engine) | recurrence expansion is the calendar phase |
