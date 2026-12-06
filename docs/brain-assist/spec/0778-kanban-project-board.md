## 778. One Kanban component, and the project board on work tickets (ERI Work, ERI Task) (2026-11-30, branch `docs/spec-kanban`)

Design only, no code. Two different tools share one board component: this section defines the **component** (§778.2) and the **project board** (tool A, card-board style: agile work and ticketing, persistent, shared by people, agents may be put on a single card). Tool B, the board an agent keeps for its own session (ephemeral), is [§779](0779-kanban-session-board.md) and only reuses the component. Builds on §58 (tickets), §85 («Assegna a ERI»), §106 (goals, project budget), §427/§433 (hand-off record and its board), §79 (ERI Task shows work tickets read-only), §73 (keys per person or per work space), §55 (ERI Code in work spaces).

**Decision of the design, in one line: tool A is a new VIEW and a few additive fields on the existing work tickets. There is no second task system.** ERI Task's personal tasks (CalDAV, §36) have no status, no assignee-person and no project, so they cannot carry a board; they stay lists.

### 778.1 What exists today (read in the code, 2026-11-30)

| Piece | Where | What it is today | What it means for the boards |
|---|---|---|---|
| Work tickets | mem0-api Postgres, `brain_tickets` + comments, links, events, labels, statuses (§58, migration `0007`); `mem0-api/tickets.py`, `ticketing/*` | Project-scoped, **work spaces only** (`422 tickets.work_only` in a personal space). Status + category (`backlog·unstarted·started·review·done·cancelled`), editable workflow per project, `priority`, one `assignee` (a member who can read the project, or `agent:eri`), `due`, `parent_id`, `estimate`, `labels`, `version` + `If-Match`, `Idempotency-Key`, full event log, links `pr·commit·branch·code_session·ticket·…` with **`relation` `blocks·blocked_by·relates·duplicates`**, goals above tickets (§106) | Columns, priority, dependencies, PR/commit links, history and multi-user rights already exist. Missing: an **order inside a column** (no position column on tickets; only goals have one). `design/work-phase2.md` §12 had planned «board by category, drag = transition with `If-Match`»: never built |
| Ticket UI | web `mem0-dashboard/js/work/*`, `js/tabs/lavoro.js`; Android/iOS `core:brainshell` `work/WorkTickets.kt`, `WorkTicketSheet.kt` | **List and sheet only, no board view** (searched: no board, no drag) | Tool A adds the board next to the list |
| ERI Task | `core:tasks` (Android + iOS, Compose Multiplatform), desktop = the web client in a Tauri shell; backend `assist/tasks` on CalDAV or Vikunja (§36) | Personal lists. «Lavoro: assegnati a me» (§71.2, §79) is a **read-only** list of open work tickets; «nothing is edited or completed from here», no space switcher. `TaskBoard.kt` is NOT a kanban: it is the set of views Today/Upcoming/Inbox | Putting an editable project board in ERI Task **reverses part of §79**: decision 1 |
| ERI on a ticket | brain-assist `tickets/eri_work.py` (§85): `GET/POST …/tickets/{ref}/eri {plan?, model?}`, `…/eri/execute`, `…/close-with-pr` | The person taps; ERI Code starts a session on the ticket (Plan mode by default), the ticket gets a `code_session` link and the session row a `ticket_id`; ERI comments in the ticket; «Esegui il piano» runs the approved plan; closing links the PR. A second tap returns the open session. **It sets `assignee = agent:eri`, overwriting the person** (`eri_work.py:392`); a person's PATCH with that value is `422 tickets.eri_by_action` | This already is «an agent takes the card». It follows the ERI Code permission modes. Its only flaw for a board is the overwritten person |
| Hand-off record | `brain_ticket_assignments` (§427, migration `0019`), `AGENT_HANDOFF_RECORD`, **off by default and the migration is not applied automatically**; web `js/tabs/lavagna-agente.js` (§427.4, §433) | Agent-to-agent assignments with status `queued·running·blocked·done·failed`, a tree, a board of one agent's assignments | A board by **agent** already exists on the web (hidden section). Not used for people. Left alone in v1 (see §778.9) |
| Agents' door | `assist/tickets/agent_gateway.py` (§66): space-bound MCP tokens, per-space policy `allow·approve·deny`, `max_writes_10m` | Agents read/create/comment/claim/transition tickets as the token's person, with approvals | Unchanged; an agent that moves a card goes through the same policy |
| Live updates | none on tickets (no SSE); `GET …/tickets?updated_since=` and the event log | Push notifications of the ticket notifier (§59) | Board refresh = poll `updated_since` while visible, plus push. **No new channel** |

### 778.2 The shared component («ERI Board»)

One **behaviour**, three **renderers**. Kotlin, JS and TypeScript cannot share code, so what is shared is a *contract*: the JSON shapes below, the pure functions (rank, move, reducer, column mapping) and a **golden file** that all three test suites read (the pattern of `eri-pi/core/policy/golden.jsonl`).

| Renderer | Where | Used by |
|---|---|---|
| Compose Multiplatform, new module **`core:kanban`** (depends on `core:designsystem` only; brainshell, tasks and chatui add it) — Android and iOS | `apps/brain-android/core/kanban/` | Work (brainshell), ERI Task, ERI Code (chatui, §779) |
| Web, `mem0-dashboard/js/kanban/{model.js,ui.js}` (pure model + DOM, no build step, i18n it/en); the **desktop apps are this web client** | `mem0-dashboard/js/kanban/` | Work project page, Task, Code chat; absorbs the rendering of `lavagna-agente` (its model stays; it becomes a data source of the component) |
| Terminal, `eri-pi/core/src/board/{model.ts,tui.ts}` | QuERI | §779 only (tool A is not in QuERI) |

**Golden file:** `shared/board-golden/board.jsonl` (new folder; name final at implementation), generated by a small script next to it, covering rank between two neighbours, move into a column at an index, column mapping, delta reducer (idempotent by `rev`), card-sort for display. The new component must not be named `TaskBoard`/`BoardView` (taken in `core:tasks`).

**Data shapes (JSON, additive, unknown keys ignored by old clients).**
```
Board  { id, scope: "project"|"session", rev, columns[], cards[], can{ edit, move, create, close, assign, run } }
Column { key, label, category, wip? }          // project: the workflow's statuses; session: the 5 fixed columns of §779
Card   { id, ref, title, body, prompt?, column, rank, priority, labels[], due?, assignee?{id,name},
         executor?{kind,label,state}, blocked_by[]{ref,open}, children{done,total}, progress?, links[]{kind,ref}, version }
Delta  { rev, cards[], removed[], order? }     // full changed cards, never patches: trivial and idempotent
Op     { op: "move"|"edit"|"create"|"assign"|…, card, … }   // the closed set per scope (§778.5, §779.4)
```
**Rank.** A string between two neighbours (fractional indexing, base-62, `>` and `<` compared as strings); a reorder writes **one** card. When a rank passes 32 characters the server rebalances the column in one transaction. The same function (golden-tested) is used by A and B.

**Gestures.** Wide screens (tablet, web, desktop): all columns side by side, drag a card between and inside columns, click opens the card sheet. Phone: one column at a time (a pager with a column strip on top), long-press then drag to the strip's chip or the «Sposta in…» menu in the sheet (drag across a pager is unreliable on a phone). Every gesture has a menu equivalent (accessibility); read-only boards have no handles.

**Card sheet (in the component, no deep link needed).** title, description, priority, due, assignee, status/column, blockers, the agent section; «Apri nel Brain» for attachments, comments and links (the full ticket sheet stays in the Brain app, §84).

### 778.3 Tool A — the project board: model and API

**Substrate: `brain_tickets`.** A card is a ticket; a column is a workflow status of the project (**cancelled** is hidden in a collapsed «Archiviate» strip; **Backlog** is a column). Default columns: Backlog · To do · In progress · In review · Done (§58.2); a project admin edits them with the existing `PUT …/workflow`, so nothing new to maintain. Applies to **work projects only** (`422 tickets.work_only` is kept; a personal project has no board).

**New fields (one additive migration, `0022_ticket_board`, next free number at implementation; `IF NOT EXISTS`, rollback file, the `ensure_*` mirror, run through `scripts/db-migration-rehearsal.sh`; older images ignore it):**
- `brain_tickets.rank text NULL` + index `(project_id, status, rank)`. **No backfill:** a column with NULL ranks is sorted by `updated_at` and the server writes ranks on the first move into it (lazy, one transaction). Never exported to tracker sync (§69: the tracker wins; rank is local); a synced ticket moved from outside lands at the column's end.
- `brain_tickets.agent_prompt text NULL` (≤ 8 KiB): extra instructions for the agent. Empty = the description is used. It is never copied into events (the §58.2 rule for bodies).

**Routes (mem0-api, both doors like the other ticket routes; brain-assist forwards under `/v1/app/spaces/{sid}/…`).**

| Route | What | Capability |
|---|---|---|
| `GET /spaces/{sid}/projects/{pid}/board?since=<rev\|iso>&assignee=me\|<id>&label=&q=` | `Board` (columns from the workflow, cards **lightweight**: no body beyond 280 chars, no comments), `rev` = max `updated_at` as an opaque token; with `since` only the changed cards (+ `removed`); `can{…}` for the caller | `tickets.read` (a project-scoped member: their projects only) |
| `POST /spaces/{sid}/tickets/{ref}/move {status, before?, after?, version?}` | **one atomic call**: the existing transition rules (`tickets.close` to enter/leave a done/cancelled status, `409 tickets.conflict` + `detail.current`) **and** the rank between `before`/`after` (ticket refs of the target column). A reorder never fights a concurrent text edit: `version` is optional here (as in `transition`) and rank is not part of the version check | `tickets.write` |
| Existing `POST …/projects/{pid}/tickets` with `status` | quick-add in a column (+ `Idempotency-Key` from the client, so a double tap does not duplicate) | `tickets.write` |
| Existing `PATCH …/tickets/{ref}` | title, body, `agent_prompt`, priority, due, assignee, labels, `parent_id` (sub-cards), with `If-Match` | `tickets.write` |
| Existing `…/links` with `relation` | dependencies: `blocked_by`/`blocks` between tickets of the same space | `tickets.write` |

Errors added: `422 board.rank` (neighbours not in the target column), `409 board.blocked_by` (agent start while an open blocker exists, see §778.4). Events: `field`/`status` events get `via: board`.

**People.** `assignee` stays the **person responsible**: any member who can read the project (§58.4); the picker lists exactly those. One person per card (the schema has one); no watchers in v1. A project-scoped member sees and moves only their projects' cards; `guest_readonly` gets a read-only board.

**Progress («stato di avanzamento»).** Per card: sub-cards done/total (`parent_id`); per column: count; per project: done / total of live tickets (cancelled out), and the goals' bars of §106.1 above the board. No new store: computed by the board route.

### 778.4 The agent on a card

**Rule 0: nothing starts by itself.** Moving a card to «In progress» **never** starts an agent; starting is the explicit button on the card (**«Fai lavorare ERI»**, or **«Prepara un piano»**, exactly the two actions of §85), by a person who has ERI Code in the project (`require_code`, §55.1) and `tickets.write`. A routine of the project (§106.2) is the owner's own scheduling and is untouched. There is no «run all cards»: batch execution of a project backlog is **not done** (out of scope on purpose).

- **One agent-run per ticket**, as today (a second tap returns the open session). It is an ERI Code session: it runs **as the person who tapped**, in the permission mode of ERI Code (Plan by default for «Prepara un piano», then Classic; **Full-auto never in a work space**, `modes.py`), with the same approval cards on that person's phone, the same project budget (`work_budget`, §106.3: at a hard limit the start is refused `409 board.budget`), and the same loop guard.
- **Model choice on the card:** the existing `model` field of `POST …/eri`, with the picker listing the registry **of the work space** (the space's own keys, §73.2; a member's personal key is never offered) and the local models. A model outside the egress claims of the session cannot be used (`ecs1`, §25.1).
- **Change to §85 (the one deliberate change to existing behaviour):** a new start **no longer overwrites `assignee`**. The person stays responsible; «agent working» is derived from the open `code_session` link, shown as a chip (`ERI · lavora · piano da approvare · PR #12`). `agent:eri` in `assignee` stays valid for tickets that already have it (shown as «ERI», person empty) and the `assigned` field of `GET …/eri` becomes «has an open session». `tickets.eri_by_action` stays. Tests of §85 are updated, none removed.
- **Blocked by:** an open `blocked_by` ticket makes the start answer `409 board.blocked_by` with the blockers; the sheet offers «Avvia comunque» (a deliberate second tap, logged in the ticket's events).
- **Result:** ERI's comments, the PR link and the move to review/done follow §85 unchanged. The card shows the chip and, for those who may open it, the session (§85.2 visibility rules: a member without ERI Code sees that ERI works, not the session).
- **Other agents (the roster of §427):** not in v1. When `AGENT_HANDOFF_RECORD` is on and its migration applied, the card shows the existing hand-off chip (§433); choosing another agent for a card comes later, through the same record, not through a new field.

### 778.5 Where it appears

- **ERI Work (Android/iOS `brainshell`, web):** in the project page a **«Lista / Bacheca»** switch (the list stays); the board is the default on tablet, web and desktop, the list on phone.
- **ERI Task (Android/iOS, desktop/web):** the drawer gets a **«Progetti»** section (only when the person turned the work list on, the §79 switch, and the server answered `available: true`), one entry per work project the person is a member of (`GET /v1/tasks/work/projects`, brain-assist, uses the person's token, nothing stored on the phone beyond the board cache). It opens **the same board** and is **editable** according to the person's rights. This lifts the «read-only» of §79 for projects; the list «Lavoro: assegnati a me» stays read-only as it is. ERI Task has no space switcher and gets none: projects are listed with their space name.
- **Phone offline:** the last board is kept for reading; edits need the network (a conflict-free offline queue for ranks is not done).
- **Notifications:** assignment to a person, an agent finishing, a blocker closing: the existing ticket notifier (§59) and the notification categories of §769; text never carries the card's title on the lock screen (private lock screen, §769).

### 778.6 Screens (ASCII)

Wide (web, desktop, tablet):
```
 ACME Web  ·  Lista [Bacheca]        Mie ▾  Etichette ▾  Cerca…            ▓▓▓▓▓░░░ 5/8   + Scheda
 Obiettivo: Lancio 1.0  ▓▓▓▓░░ 4/7
┌ Backlog (3) ───┐┌ Da fare (2) ───┐┌ In corso (2) ──┐┌ In review (1) ─┐┌ Fatto (4) ─────┐
│ ACME-14  ▲▲    ││ ACME-9   ▲     ││ ACME-7   ▲▲▲   ││ ACME-5         ││ ACME-2        ✓│
│ Pagina prezzi  ││ Login SSO      ││ Export CSV     ││ Fix refresh    ││ …              │
│ Alice  18/12   ││ Bob   ⛔ACME-7 ││ Alice   ERI ◔  ││ Bob   PR #12   ││                │
│ [+ aggiungi]   ││ [+ aggiungi]   ││ 2/3 sotto-sch. ││                ││                │
└────────────────┘└────────────────┘└────────────────┘└────────────────┘└────────────────┘
 ▲ priorità · ⛔ bloccata da · ERI ◔ agente al lavoro · scadenza rossa se passata
```
Phone:
```
┌──────────────────────────────┐
│ ‹  ACME Web        ▓▓▓▓░ 5/8 │
│ Backlog│Da fare│[In corso 2]│…│  ← column strip, tap or swipe
│ ┌──────────────────────────┐ │
│ │ ACME-7  ▲▲▲  Export CSV  │ │
│ │ Alice · 20/12 · ERI ◔    │ │
│ └──────────────────────────┘ │
│ ┌──────────────────────────┐ │
│ │ ACME-8  ▲   Report PDF   │ │
│ └──────────────────────────┘ │
│                    ( + )     │
└──────────────────────────────┘
```
Card sheet:
```
 ACME-7 · Export CSV                      In corso ▾   ▲▲▲ Alta ▾
 Assegnata a  [Alice ▾]      Scadenza [20/12/2026]     Etichette [export]
 Bloccata da  — (aggiungi)   Sotto-schede 2/3
 Descrizione  ……………………………………………   (markdown)
 ┌ Agente ──────────────────────────────────────────────────────┐
 │ Istruzioni per l'agente (vuoto = usa la descrizione)         │
 │ …………………………………………………………………………………………………………………               │
 │ Modello [locale ▾]   Modalità: Piano prima ● / Subito ○      │
 │ [Prepara un piano]  [Fai lavorare ERI]   (mai in automatico)  │
 │ ERI · piano da approvare · PR #12      [Apri sessione]       │
 └──────────────────────────────────────────────────────────────┘
 [Apri nel Brain: allegati, commenti, link]
```

### 778.7 Security, rights, privacy

1. **Rights are the ticket rights (§58.4), unchanged:** not a member = `404`; read = `tickets.read`; drag/edit/create = `tickets.write`; into or out of a done/cancelled status = `tickets.close`; delete (not in the board) = `tickets.delete`; workflow edit = admin. The component hides what `can{}` says is not allowed; the server decides.
2. **Several people on one project:** optimistic concurrency by `version` for edits; moves are last-writer-wins on rank but each ticket's status change is checked against its version when sent; a stale edit gets `409 tickets.conflict` with the current card and the sheet shows «cambiata da <nome>: tieni la tua / usa la nuova». Refresh by polling `since` (≈5 s while visible, none in background); no presence indicator in v1.
3. **An agent never exceeds the person who started it**, and never starts from a drag (rule 0). The agents' door (§66) keeps its policy: `close`, `edit_others`, `assign_others` need approval; the board does not widen it.
4. **Keys and spend:** work cards use the **space's** keys and budget only (§73.2); personal keys never touch a work card; spend is recorded through `work_budget.record_code_run` as today.
5. **Privacy:** the board lives in the work space, visible to its members by project rights; card text is not copied into the audit/event diff or into notification bodies; nothing is mirrored to a personal space. Synthetic examples only in docs and tests.
6. **Guests and external:** unchanged (`trust`, `guest_readonly`); tracker-synced fields stay read-only as in the sheet.

### 778.8 Tests and what is verified

mem0-api `test_tickets_board.py` with the existing harness: board shape per workflow, lazy rank, `move` with before/after across columns, rank rebalance, conflict, `tickets.close` on done, isolation (other space, personal space, non-member, project-scoped member, guest), `since` returns only changed + removed, tracker-synced ticket lands at the end; `pg_tickets_check.py` + `db-migration-rehearsal.sh 0022_ticket_board` (apply, re-apply, previous images' queries, rollback). brain-assist `test_eri_work.py` updated: person kept, `assigned` from the open session, `board.blocked_by`, `board.budget`, model outside the space's registry refused. Component: golden file read by Kotlin `commonTest`, JS node test and (for §779) TS test; web DOM test for drag by menu; Compose screenshot tests of the three layouts if the repo already has them (to check). **Not verifiable on the server:** iOS rendering and drag, the Tauri desktop build, real phones: listed in the PR as manual checks.

### 778.9 Not done, on purpose

Boards on personal projects or on personal CalDAV lists (decision 1); several assignees; swimlanes; WIP limits enforced (the column field exists, unused); a board of all projects of a space; running a whole backlog with agents; agents other than ERI Code on a card (§427 remains separate); offline edits; presence; SSE for tickets; custom card colours; replacing `lavagna-agente` (only its rendering moves to the component, in a later PR).

### 778.10 Phase and estimate

Phase PR-A of the plan in [§779.9](0779-kanban-session-board.md): **about 11 agent-days** (server: migration, routes, §85 change 3.5; component model + goldens + Compose `core:kanban` 3.5; web component 1.5; Work + Task integration, iOS wiring 1.5; i18n, docs, tests 1). It touches no file of the four jobs in flight (§771 phase 1, `/model`, notifications phase 2, recovery kit). If the PR gets too big it splits cleanly into server (3.5 d) and clients (7.5 d).
