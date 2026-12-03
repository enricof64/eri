## 835. Customizable Today (per-person widget list) (2026-12-03, branch `today-widgets`)

The general Today («Oggi») of ERI Brain shows a list of widgets the person chooses in Settings. Follow-up A of the
remove-work census (SPEC §834). Settings are web-first: the web writes the list, the apps only read it.

### 835.1 Contract

- **Storage.** A per-person field `today_widgets` in the chat/app prefs: `GET/PUT /v1/app/chat/prefs`
  (`brain-assist/assist/chat_prefs.py`, SPEC §37.3). No new endpoint.
  - `null` (GET) = never customised = **the default set**. A client resolves `null` itself.
  - A list = the enabled widget ids, in display order. `[]` is valid («show none»).
  - PUT `{"today_widgets": [...]}` replaces the list. Unknown ids are **ignored** (dropped, not refused), repeats
    are dropped, the order is kept. At most 24 ids in the request and 40 characters per id (else 422).
  - PUT `{"reset_today_widgets": true}` removes the field (back to the default set; a widget added to the
    default in a later release then reaches this person too).
- **Registry** (`TODAY_WIDGETS`, in default order; mirrored in `mem0-dashboard/js/tabs/today-widgets-model.js`):

  | id | Widget | In the default set |
  |----|--------|--------------------|
  | `kpi` | the four numbers (memories, documents, tasks, history) | yes |
  | `brief` | «ERI's brief» (insights + prompt chips) | yes |
  | `agenda` | Agenda | yes |
  | `task` | Tasks | yes |
  | `people` | People (birthdays, reminders) | yes |
  | `health` | System health | yes |
  | `ingest` | Recent ingest | yes |
  | `journal` | Latest journal | yes |
  | `projects_overview` | Projects overview | **no** |

  The default set is `TODAY_DEFAULT` = everything above except `projects_overview`, in that order: it is exactly
  what Today showed before this section, so nothing changes for a person who does nothing.
- **Layout (web).** `kpi` is a band above the columns. The other enabled widgets fill two columns in order
  (the first half, rounded up, on the left); a `task` and `people` that are neighbours in one column share a row.
  For the default set this is the previous arrangement (left: brief, agenda, task|people; right: health,
  ingest, journal).
- **Projects overview.** One call `GET /v1/me/work` (the person's open tickets per project) plus
  `GET /v1/spaces/{sid}/projects` for each work space. Rows: the projects that are not archived (active or
  paused), those with open work of the person first, with status and counts (assigned, urgent, due soon, in
  review). No work space = an empty state. Up to 6 rows; the card title leads to «Progetti».
- **Settings.** Impostazioni → Aspetto → «Oggi»: a checklist (star = shown, up/down buttons for the order, no
  drag) and «Back to the default set».
- **Apps.** A client shows the widgets it supports and ignores unknown ids; the native Today (`:core:today`) has
  its own fixed card set and does not read `today_widgets` yet (not done on purpose: it needs the prefs plumbed
  into its view model; follow-up).

### 835.2 Tests and what is verified

- `brain-assist/tests/test_chat_prefs.py`: default `null`, unknown ids ignored, per person, `[]` kept, reset, bounds.
- `mem0-dashboard/tests/today-widgets-model.test.mjs`: defaults unchanged, ordering, unknown ids, layout of the
  default set, toggle/move, projects rows.
- i18n IT+EN (`tab.oggi.projects_*`, `tab.sistema.today.*`); `ui-lint` clean.
- Not verified in a browser (no running dashboard in this branch's session).
