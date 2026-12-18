# ADR 0008: The project is the unit; a space is for sharing

- Status: **accepted** (proposed 2026-10-29), implemented by SPEC §126–§131
- Amends: [ADR 0002](0002-spaces-and-native-ticketing.md) and the space switcher of
  [`docs/design/spaces-and-work.md`](../design/spaces-and-work.md) §7.1

## Context

ADR 0002 introduced spaces: the personal space plus work spaces with their own memory scope, chats,
agents, ERI Code sessions, tools and forge connections. The clients then treated the space as a
*mode*: a switcher («Personale ▾ / Lavoro ▾») in the dashboard and in ERI Brain, a remembered «active
space» sent as `X-Brain-Space` with every request, and a work shell reached by «entering» a space.

ERI Chat dropped its switcher first (§78, §95): it shows every space at once and takes the space of a
request from the open chat. The rest kept the mode, with visible costs:

- «Nuovo progetto» from ERI Chat created the project in the personal space, which no «Progetti» list
  showed, because the client had not «entered» the work space (§126).
- A work project's session or chat could be reached only by first switching space.
- The navigation said «Progetti di lavoro», «Cartelle mie», «Trasforma in progetto ERI Work»: two kinds
  of project for one person.

For one person a work space protects nobody from anything. With several people it is necessary: it
keeps a member's private life (mail, calendar, contacts, personal memories) out of what the others
see, and the others' work out of it.

## Decision

1. **The project is the unit.** A project lives in exactly one space; the space is a property of the
   project, not a mode of the client. Opening a project gives its features (ticket, CI, ERI Code).
2. **Each person has a projects space** where «Nuovo progetto» creates projects unless another is
   chosen: their preference (`projects_space`, set on the web), else the work space holding most of
   their projects, else the personal space (§126). The forms show where it goes and offer another
   space only when there are two or more (§127, §95.10).
3. **The server derives the space from what a request names** — a project, a chat folder, a
   conversation (§128). eri-brain-api stays the only authority on membership. A client may still send
   `X-Brain-Space`; one that disagrees with the resource is refused (`409 space.project_mismatch`).
4. **One list of projects** in every client, whatever their space; the space label appears only with
   two or more spaces (§130).
5. **«Modalità Lavoro» is a lens, not a wall** (§131): a per-device toggle (default from the web
   settings) that shows the work home, tickets and CI across all projects. It hides no personal
   section and does not change where requests act. The remembered active space and the switchers
   that set it are removed.
6. **The isolation of a work space does not change.** Separate memory scope, chats, agents, sessions,
   approvals, artifacts, notifications, forge connections, cloud keys; no personal tools in a work
   turn (`SPACE_TOOLS`). Whether a single-member space may use personal tools is a separate decision
   (D2, not taken); only tools that read no personal data may be added (§133).

## Consequences

- A person who never shares works with projects and folders and does not need to know what a space
  is: their projects go to one place, every list shows them, every project opens with its features.
- Installations with several people keep the same guarantees: what a member sees is what eri-brain-api
  says they may see in the space of the resource, never what a client claims.
- Clients carry less state: no remembered space, no header to keep in sync, no «enter the space» step
  before a deep link works.
- Tickets, hub and routines still exist only in work spaces. A personal project shows «Ticket: sposta
  il progetto in <spazio>» (§130); turning them on for personal projects (option A of the plan) remains
  possible later and is not needed now.
- Moving a project between spaces stays the explicit way to share it (§57, §129).

## Options considered

- **A. Every feature in every space** (tickets in personal projects, spaces only for sharing):
  cleanest model, but the largest change (tickets, sync, gateway, coding MCP, tokens, the personal
  goldens) and it loses the «no personal data in work repositories» fence. Deferred.
- **B. A projects space by default, the space derived from the project** (chosen): follows the data
  (all projects of the owner already lived in one work space), reuses all the isolation, small steps.
- **C. Only fix the defaults and the form**: half a day, but the active space stays in the clients and
  the next new flow falls into the same trap.
