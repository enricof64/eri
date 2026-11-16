## 85. «Assegna a ERI»: ERI Code works on a ticket, plans first, replies in it, closes with its PR (2026-10-18, branch `feat/ticket-assign-eri`)

The owner creates a ticket, gives it to ERI, ERI opens an ERI Code session on the project's repository and works
on it, answers in the ticket, and the person can pick the session up in ERI Code at any time; when the ticket is
done it is closed with the PR that solved it. Builds on §25 (ERI Code, §25.16 Plan mode, §25.18 uploads), §55
(ERI Code in work spaces), §58–§61 (tickets, internal door, attachments), §69 (tracker sync), §84 (the ticket
sheet). **No migration**: the session ↔ ticket link is the ticket's own `code_session` link (§58.3) plus the
session row's `ticket_id` column (§54.5, already there). Modules: brain-assist `assist/tickets/eri_work.py` (new),
`assist/code/service.py` (hooks), `assist/code/texts.py`; mem0-api `tickets.py`, `ticket_sync.py`;
`brain_core/scopes/tickets.py`; Android `core:network` (`work/Work.kt`, `WorkRules.kt`, `net/WorkApi.kt`),
`core:model` (`history/Code.kt`), `androidApp` (`ui/work/WorkTicketSheet.kt`, `WorkViewModel.kt`), `app-chat`
(`ui/CodeScreens.kt`); web `js/work/{api,model,ticket-ui}.js`, `js/chat/code-ui.js`, `nginx.conf`.

### 85.1 ERI in the ticket model (mem0-api)

- **`agent:eri`** (`tickets.ERI_ACTOR`) is ERI as an assignee and as the author of its replies. The `:` marks a
  non-person, as `sync:<provider>` does: never a member, never notified (§59.3 skips it), not in «my work».
- **Assignee.** Only brain-assist sets it, through the internal door with `via` `eri…` (when it starts a
  session). A person's `PATCH`/create with `assignee: agent:eri` → `422 tickets.eri_by_action`; an MCP token's
  internal call too. An editor that sends every field back with ERI unchanged keeps it (no error).
- **ERI's comments.** `POST …/comments {body, as_eri: true}` on the internal door with `via` `eri…` writes a
  comment whose `author` is `agent:eri`; the rights checked are those of the person named by `as_user` (the
  session's driver, §55.5), and that person stays the event's `actor` (`via: eri:code`). Anywhere else
  `as_eri` → `422 tickets.bad_author`. Nobody edits ERI's comments (`tickets.not_author`); owners/admins may delete
  them as any comment.
- **Tracker sync.** ERI's replies are exported like any member comment, signed «ERI» (`author_name`); an issue
  assignee is never set from `agent:eri` (it has no tracker login). Nothing else changes: the sync still wins on
  conflicts (§69).

### 85.2 Routes (brain-assist, `/v1/app/spaces/{sid}/…`, the request IN that work space)

| Route | What |
|---|---|
| `GET …/tickets/{ref}/eri` | `{ticket_id, key, assigned, available, reason, reason_text, working, session, pr, prs, repo}` — may ERI work on it, the session on it, the PR to suggest when closing, the project's primary repo |
| `POST …/tickets/{ref}/eri` `{plan?: true, model?}` | start: «Prepara un piano» (`plan: true`, the default) or «Fai lavorare ERI» (`plan: false`). A session already open on the ticket that the person may open is returned instead (`started: false`): a second tap never starts a second one |
| `POST …/tickets/{ref}/eri/execute` | «Esegui il piano»: the ticket's session has a proposed plan → the same `plan/review approve` as ERI Code's Piano tab (§25.16); `409 tickets.eri_no_plan` otherwise |
| `POST …/tickets/{ref}/close-with-pr` `{pr, status?}` | «Chiudi con PR»: `pr` is a number (`12`, `#12`) or a link of a PR **of the project's primary repo**; the `pr` link is added, then the ticket moves to `status` (a `done`/`cancelled` one) or the first `done` |

`session` (as the ticket shows it): `{status, working, pr_url, can_open, session_mode, plan_state, can_execute}`,
plus `id`, `title`, `deep_link` (`brain://code/<id>`) **only for whom may open the session** (§55.3: a member with
ERI Code in the project; a private session, its author). A member without ERI Code sees that ERI works, not the
session.

`reason` (why ERI cannot): `closed`, `read_only` (no `tickets.write`), `not_configured`, `no_code_permission`
(`require_code`, §55.1), `client` (not the person's own app, `CODE_TOKEN_NAMES`), `no_repo` (no primary repo and no
`code_path`), `no_checkout` (neither a local folder holding it nor a space connection to clone it), `unavailable`
(ERI Code did not answer). The start answers them as `tickets.eri_<reason>` (403, 409 or 422).

### 85.3 Starting

Everything as the person (§59.1) — mem0-api with `as_user` = the caller, `via: eri:code`; the session through
the ERI Code routes themselves (`routes.create`), so every §55 rule applies unchanged:

1. The repo: a local folder holding the project's primary (`mode: worktree`), else a clone of the primary through
   one of the space's connections (`mode: clone`); never a mirror (§55.2).
2. The session opens **empty** (§28.5) with title `KEY · title`, the project, visibility `project`, the person's
   default model and **default permission mode** (no `permission_mode` sent: no new bypass; approvals go to the
   driver's phone as always). «Prepara un piano» adds `session_mode: plan` and `openspec_init: true` — the
   action is the consent to `openspec init`, which only writes into the session's own branch.
3. The session row gets `ticket_id`; the ticket gets a `code_session` link (`ref` = session id, `meta.deep_link`).
4. The ticket's files (its own and its comments', at most 10, each ≤ 20 MB, read from `TICKET_FILES_DIR`
   without following links, §84.1) go to the session's `.uploads/` (§25.18); the rest are named in the task.
5. The first message: `KEY · title`, the project, type and priority, what ERI should do at the end, the
   description, the last 30 comments, the files. Text written outside the members (`trust` ≠ `member`, a synced
   stranger) is wrapped as data (§39).
6. ERI is assigned. «Fai lavorare ERI» moves the ticket to the first `started` status («In corso»);
   «Prepara un piano» **keeps the ticket's status** («Da fare»): planning is not work yet. A stale version is
   retried once.
7. ERI's first comment: «Ho iniziato a lavorarci nella sessione ERI Code «…»» / «Sto preparando un piano…».

### 85.4 ERI's replies while it works (the ERI Code watcher, as the driver)

- **The plan** (`plan` event entering `proposed`, once per state change): the first time ONE comment with the
  proposal (≤ 3000 characters) and its steps, and how to go on («Esegui il piano» or open the session); each
  revision a short «Piano aggiornato (revisione n, k passi)» with the steps. The run that produced it adds nothing.
- **A finished run** (`done` without `more`): ONE comment — «Ho finito questo giro di lavoro», «Mi serve una tua
  risposta…» (the answer ends with a question), or «Mi sono fermato (…)» — then the end of the run's text
  (≤ 1500 characters), the files changed and, when found, the PR. A queued follow-up writes nothing.
- **A PR**: a link in the run's text, or the draft PR approved on the phone (§25.10), that is a PR **of the
  project's primary repo** and not linked yet: `pr` link (`meta.number`, `meta.session`), the ticket moves to the
  first `review` status («In revisione»), the approved draft PR is said in its own comment («Ho aperto la PR: …»).
  A PR of another repo is never linked.
- **«Esegui il piano»** moves the ticket to «In corso» (forward only: a ticket is never moved back or reopened).
- The driver is re-checked first (`service.acting`, §55.6): someone who left the space, or lost ERI Code there,
  gets nothing written in their name. A failure here is logged and never stops the session.

### 85.5 Closing with a PR

On a «done» status of a project with a repository the clients offer the PR: the session's (`pr` of `GET …/eri`),
else a number or a link. The server canonicalises it (`<repo web url>/pull/<n>`, `/pulls/<n>` on Forgejo) and
refuses anything else (`422 tickets.bad_pr`: another repo, the mirror, credentials in the URL, not a PR),
`422 tickets.no_repo`, `403 space.forbidden` without `tickets.close`. With the tracker sync on, the issue follows
the closed ticket through the existing outbox (§69); nothing here touches the tracker.

### 85.6 Clients

- **Android** (the ticket sheet, §84.3): «Assegnato a» lists **ERI** next to the people when it may work on the
  ticket (choosing it = «Prepara un piano»); an **ERI** card with «Prepara un piano» (first, filled) and «Fai
  lavorare ERI», disabled with the reason in words; once a session is on it, what ERI is doing («ERI sta
  preparando un piano», «Il piano di ERI è pronto», «ERI sta lavorando»), «Esegui il piano» with a proposed plan
  and «Apri sessione» (ERI Chat's Code, `WorkHandoff.code`). ERI's comments are signed «ERI». A «done» status
  opens «Chiudere con una PR?» (the session's PR prefilled; «Chiudi con PR» / «Chiudi senza PR»).
- **ERI Chat** (Code): a work session of a ticket has a «Ticket» chip that opens it (`ticket_link`,
  `brain://work/<space>/tickets/<id>`, handled by the ERI Brain app).
- **Web**: the same in the ticket drawer (ERI in the assignee select, the ERI section, «Apri sessione» opens the
  web chat's Code, «Chiudi con PR» as a prompt when saving a «done» status); a «Ticket» button in a Code
  session's header opens the drawer. `nginx.conf` lets through `…/tickets/<ref>/(eri|eri/execute|close-with-pr)`.
- **ERI Code session JSON** (work sessions only): `ticket_link` next to `ticket_id`. A personal session is unchanged
  (the §55.8 golden holds).

### 85.7 Tests

- mem0-api `tests/test_tickets_api.py::test_eri_assignee_and_replies_only_through_brain_assist`
  (`tickets_harness.scenario_eri`): ERI assigned only through the internal door with `via eri…` (not a plain
  edit, not an MCP token, not at create), kept by a full-form edit, out of «my work», listed with
  `assignee=agent:eri`; ERI's comment authored by ERI with the person as the event's actor; nobody else writes as
  ERI; the driver cannot edit it; a non-member cannot have ERI write for them.
- brain-assist `tests/test_ticket_eri.py`: the session on the primary (worktree, else a clone through the space's
  connection, never the mirror), default permission mode, files in `.uploads/`, the ticket as the first message
  with a stranger's comment wrapped, both link directions, ERI assigned, one hello, every write as the person with
  `via eri:code`, a second tap returns the same session; no repo / no ERI Code / read-only / closed / another space /
  non-member start nothing; who cannot open the session sees only that ERI works (also a private session); one
  comment per finished run, none for a queued follow-up, a PR of another repo not linked, the project's PR linked
  and «In revisione», never moved back; the approved draft PR linked once; no reply for a driver who left; «Chiudi
  con PR» (number, link with a suffix, bad inputs, the mirror, no repo, no close right); the plan flow (Plan mode
  with consent, status kept, one plan comment with the proposal and steps, one «Piano aggiornato» per revision,
  «Esegui il piano» = `plan/review approve`, refused to whom cannot drive and once the plan is approved).
- Android `core:network` `WorkTest`: `isEri`, `prInput`, `EriStatus` decoding (with and without the session id),
  ticket links; the four calls carry `X-Brain-Space`.
- Web `tests/work.test.mjs`: `eriView` by state, `prInput`, the drawer's wiring, the API paths, the nginx route.

### 85.8 Decided in this PR (open to the owner's review)

- «Prepara un piano» is the default (first button; ERI in «Assegnato a» means it) and keeps the ticket in
  «Da fare» until «Esegui il piano»; «Fai lavorare ERI» moves it to «In corso» at once.
- The plan action is the consent to `openspec init` in the session's branch (no extra checkbox on the ticket).
- ERI's replies are written for the driver (their rights; they are the event's actor), so the reporter or the
  assignee is notified of them (§59.3) and the driver is not pushed twice (ERI Code already pushes the run's end).
- A PR is detected only as a link of the project's primary repo; a closed ticket is never reopened by ERI.

### 85.9 Not in this PR

- Choosing the model or the visibility of ERI's session from the ticket (the person's defaults; the session can
  be made private from ERI Code).
- Checking on the forge that a typed PR exists (only that it is a PR link/number of the project's repo).

