## 59. ERI Work, Phase 2 PR 2: ERI's ticket tools, «my work», feed, notifications (2026-10-15, branch `feat/work-p2-tools`)

[Design](../../design/work-phase2.md) §2 (notifications), §4, §8.1, §12 PR 2; on top of §58. Modules: brain-assist
`assist/tickets/` (`client.py`, `tools.py`, `notifier.py`), `assist/orchestrator.py`, `assist/spaces.py`;
mem0-api `tickets.py`, `spaces.py`, `project_move.py`.

### 59.1 ERI's ticket tools (work spaces only)

`ticket_list`, `ticket_get`, `ticket_create`, `ticket_update`, `ticket_comment`.

- **Offered only in a work space**, to the chat clients (no closed channel profile), **after** the role's
  built-in and device tools and before MCP tools. The personal tool block and prompt are byte-identical
  (golden); in a work space the block is the personal one plus these five (design §13, decision 9). In the
  personal space a call the model invents is refused like any tool not offered, and the handlers refuse
  too.
- **As the person.** Every call goes to mem0-api's internal routes with `as_user` = the person speaking
  (`spaces.person`), never the space's scope, and `via=eri` (`eri:<agent>` when a space agent runs): the
  person's membership, project scope and capabilities decide (§58.4). They are in `SPACE_TOOLS` and not in
  `SELECTED_DENIED`: a project-scoped member uses them on their projects.
- **Writes in two steps** (as §35, §47): a draft and a Yes/No card first; the write only from a later turn
  whose message is an explicit «sì», with `confirm_id`, by the **same person in the same space**, within 10
  minutes. A create sends `Idempotency-Key: eri-<draft id>`. An update carries the version read when the
  draft was made: if the ticket changed meanwhile nothing is written and ERI says so.
- **Untrusted text.** Titles, bodies and comments with `trust` other than `member` (or a remote author)
  reach the model wrapped (`wrap_untrusted`, §39).

### 59.2 mem0-api

| Route | Who | What |
|---|---|---|
| `GET /v1/spaces/{sid}/tickets?open=true` | as §58 | new filter: not done / cancelled |
| `GET /v1/spaces/{sid}/tickets/feed?after=&limit=&wait=` | `tickets.read` | the space's ticket events after `seq`, oldest first, only for projects the caller reads; `wait` ≤ 25 s long-polls; `next` = the cursor to send back. Field names and non-text values only, as the event log |
| `GET /v1/me/work` | any person | per work space (a bound token: its space only): open tickets assigned to them, those due within 3 days, those they reported now in a `review` status; counts; at most 20 per list. For the brief (opt-in, PR 12), ERI Task and the apps |
| `/v1/internal/spaces/{sid}/…?as_user=&via=` and `/v1/internal/me/work?as_user=` | service credential | every route of §58 and the two above, **as the person** named: the same rules, applied to them. `as_user` must be an active person (`422 tickets.bad_person`); `via` ∈ `eri`, `eri:<agent>`, `mcp:<token>` (`422 tickets.bad_via`), recorded in the events |
| `GET /v1/internal/tickets/events?after=&limit=` | service credential | every work space's events after `seq` with the ticket's key, title, reporter, assignee, space and project names — for the notifications. `after` < 0 answers no events and the current end of the log |

All of them: `404 spaces.disabled` with the flag off.

**Tokens bound to a space** (§50.4) are now refused on the URLs of every other space — spaces, members,
projects, links, project members, audit, tickets (`403 space.token_bound`), including the person's own
`personal:` space. Before, only the `X-Brain-Space` header was checked.

**Move preview** (§57): `counts.tickets` — the project's tickets, which move with it (their space is the
project's). Into a personal space they are kept and hidden (§58.1).

### 59.3 Notifications

A brain-assist worker (`tickets_notify`, every `TICKETS_NOTIFY_TICK_S` = 30 s; `TICKETS_NOTIFY=0` turns it off;
nothing with `SPACES_ENABLED` off) reads `/v1/internal/tickets/events` and pushes:

| Event | To | Title |
|---|---|---|
| created with an assignee, or assignee changed | the new assignee | «ACME-12 assegnato a te» |
| comment | the reporter and the assignee | «Nuovo commento su ACME-12» |
| moved to done / cancelled | the reporter | «ACME-12 chiuso» / «annullato» |

Never to the actor, never to non-persons (`sync:…`), one notification per person and event. Each recipient
is checked **now** against the space (`/v1/internal/spaces/{id}/context`): someone who left, or a
project-scoped member outside the project, gets nothing. The push carries the space (never WhatsApp,
§54.6), category `message`, deep link `brain://work/tickets/<id>` (the apps open it from PR 4/5). The cursor
is a small JSON file next to the history (`TICKETS_NOTIFY_STATE`); the first run starts at the end of the log
(no replay); delivery is at most once.

### 59.4 Tests

- brain-assist `tests/test_tickets_tools.py`: not offered nor executed in Personal; offered after the role
  block in a work space; every call as the person with `via=eri`; two steps (no write before the «sì», not by
  another member, idempotency key); version carried and conflict reported; external text wrapped; errors in
  plain words; notifications (recipients, never the actor, re-check, cursor from the end, flag off).
  `test_spaces_turns.py`: the work block is the personal block plus the five tools, appended.
- mem0-api `tests/test_tickets_api.py` + `tickets_harness.py` (`scenario_feed_work_internal`, on the
  in-memory stores and on real Postgres through `pg_tickets_check.py`): feed in order and filtered by
  project, long-poll, «my work» across spaces and for a bound token, the internal door as a person (non-member,
  non-person, bad `via`, non-service refused), service-wide events, bound tokens refused on another space's
  spaces/projects URLs; the real server refuses the internal routes to every non-service credential.
  `test_project_move.py`: the plan counts the tickets.

### 59.5 Decided in this PR (open to the owner's review)

- The internal door reuses the public router (same code, `as_user`), rather than a second set of routes.
- Notifications are at most once (a crash may skip one, never repeat it) and start from «now» on the first
  run.
- A comment notifies the reporter and the assignee, not every past commenter (no «watchers» yet).

### 59.6 Not in this PR

- **Nightly consolidation, hierarchy and insights for work scopes** (found while preparing the flip): the
  scripts list scopes through `/v1/users`, which hides space scopes, so work memories get no consolidation.
  Not small: five scripts (`consolidate`, `hierarchy`, `insights`, `full-consolidation`, `memory-hygiene`) with
  their own HTTP helpers would each need a service-only listing of the work scopes and an `X-Brain-Space`
  header on every call naming one (§50.3), and insights need a product rule (whom a work insight is for).
  Planned as its own PR (see the design, §12).
- Moving a ticket between projects (`POST …/tickets/{id}/move`) — with the hub (PR 3/4).

