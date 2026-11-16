## 71. ERI Work, Phase 2 PR 12: work in the morning brief and in ERI Task, opt-in — backend (2026-10-15, branch `feat/work-p2-brief-task`)

[Design](../../design/work-phase2.md) §10, §12 PR 12; owner decision 1 (off by default). Modules:
`brain-assist/assist/agenda/work.py`, `agenda/prefs.py`, `agenda/routes.py`, `agenda/brief.py`, `jobs.py`,
`history/service.py` (`context_omit`), `tasks/routes.py`. The apps' screens are the UI agent's.

### 71.1 The brief

- Off unless the person turns on `work_in_brief` (`PUT /v1/agenda/prefs`). New: `work_in_brief_spaces` (work-space ids;
  empty = all of theirs; `422 agenda.work_spaces` otherwise). Off → the brief, its facts and its text are exactly as before,
  and `/v1/me/work` is not even asked.
- On: at brief time, `GET /v1/internal/me/work?as_user=<person>&via=eri` (SPEC §59). Their **current** memberships decide;
  a person removed from a space gets nothing from it. Up to 5 lines: one per space with something to say («Lavoro: 3 ticket
  assegnati a te (1 urgente, 1 in scadenza, 1 in revisione da te segnalati)»), then `KEY «title»`, due soon first, then
  assigned, then waiting in review. Titles are single-line, quoted, bounded, and marked «(esterno)» for `trust: external`.
- Where it goes: the full brief in the app's «ERI Agenda» conversation, as a «🧩 Lavoro» block. **Not** in the facts given
  to the model, **not** in the notification text (which may go to WhatsApp), and **not** in a later turn: the message
  carries `meta.context_omit`, and `history.context_messages` replaces those blocks with «[sezione di lavoro omessa]».
  The brief message is not an end-of-conversation memory turn (`meta.kind`), so nothing reaches personal memory.
- Spaces off or mem0-api unreachable → the block is left out; the brief goes on. The dry run (`POST /v1/agenda/brief`,
  job `dry_run`) returns `work` (the lines, or None).

### 71.2 ERI Task «Lavoro: assegnati a me»

`GET /v1/tasks/work` → `{list: {id: "work:assigned", name: "Lavoro: assegnati a me", read_only: true}, enabled, spaces,
available, items}`. `items` are the open tickets assigned to the person, due first: `id`, `key`, `title`, `status`,
`status_category`, `priority`, `due`, `due_soon`, `trust`, `project`, `space {id, name}`, and
`deep_link: brain://work/{space_id}/tickets/{ticket_id}` (opens the ticket in the ERI Brain app). The list is opt-in via
`PUT /v1/tasks/work/settings {enabled?, spaces?}` (off by default; nothing is asked while off). A principal working in a
space sees that space only. Spaces off → `available: false`, no items.

### 71.3 Tests

`brain-assist/tests/test_work_brief.py`: the lines (counts, order, quoting, external, max 5); off by default with nothing
asked; on, the work block is in the app's conversation only, for the chosen spaces, absent from the model's facts, the
notification and a later turn's context; no work / spaces off; prefs validation; the ERI Task list (opt-in, settings
validation, order, deep link, space filter, spaces off).

