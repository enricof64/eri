# ADR 0003 — Work tickets in Postgres, tracker sync in brain-assist, agents behind a policy

- Status: **accepted, implemented** (proposed 2026-10-15): the `0007_tickets` migration, `brain-assist/assist/tickets/` with the tracker sync engine and the GitHub provider (SPEC §68-§70)
- Design: [`docs/design/work-phase2.md`](../design/work-phase2.md)
- Amends: [ADR 0002](0002-spaces-and-native-ticketing.md) decision 3 (where native tickets live)
  and the phase of GitHub Issues sync. Everything else of ADR 0002 stands.

## Context

Phase 1 of Second Brain Work (SPEC §46, §49–§57) is merged: spaces, memberships, first-class
projects with optional repos (primary/mirror), project chats, ERI Code in projects, the switcher
and the project move. Spaces, memberships, projects and links live in the mem0 Postgres database,
behind eri-brain-api. ADR 0002 placed native tickets in brain-assist (SQLite, next to the chat
history) and GitHub Issues sync in Phase 3.

For Phase 2 the owner decided:

- a **native ticketing backbone** where tickets belong to a project of a work space;
- **GitHub Issues two-way sync first**, with Forgejo, Linear and Jira as bring-your-own-tool
  plugins later (the interface designed now);
- tickets usable **over MCP** by Claude Code, ERI Code and automations, **with approvals**, using
  the existing approval system and space-bound MCP tokens;
- tickets stored in **eri-brain-api Postgres** (migration 0007 and later);
- a GitHub token per space now, a GitHub App before the public release.

## Options considered

| | Tickets in brain-assist SQLite (ADR 0002) | **Tickets in eri-brain-api Postgres** |
|---|---|---|
| Integrity with projects and memberships | by convention (ids across two databases) | foreign keys; a project with tickets cannot vanish |
| Project move (SPEC §57) | one more store to re-key | nothing to do: the space is the project's |
| Concurrent writers (apps, ERI, sync worker, MCP gateway) | one SQLite file, one process | Postgres transactions |
| Permission authority | brain-assist re-implements the space rules | eri-brain-api already enforces them for projects |
| Search | FTS5 | `tsvector` + GIN |
| Backups and rehearsals | per-file | the existing mem0 dump and migration rehearsal |
| Cost | none new | one more router in eri-brain-api |

| | Sync worker in eri-brain-api | **Sync worker in brain-assist, data in Postgres** |
|---|---|---|
| Forge credentials | would have to be copied out of brain-assist | stay where they are (SPEC §54.7) |
| Scheduler, notifications, approvals | to rebuild | already there |
| Data writes | direct | internal eri-brain-api routes, one transaction per remote issue |

| | Webhooks first | **Polling first, webhooks optional** |
|---|---|---|
| Works behind Cloudflare + Caddy + oauth2-proxy with no change | no (public route, WAF rule, secrets) | yes |
| Latency | seconds | ~2 min (configurable) |
| GitHub rate limit | none | conditional requests: a `304` is free |

## Decision

1. **Native tickets live in eri-brain-api Postgres** (`0007_tickets` and later), under the project;
   the ticket's space is the project's space (no copy of `space_id`). The API is
   `/v1/spaces/{sid}/…tickets…`, work spaces only, behind `SPACES_ENABLED`.
2. **Tracker sync runs in brain-assist** with the space's forge credentials and writes through
   internal eri-brain-api routes; a mapping table, an outbox and per-field three-way merge (remote wins
   on true conflicts, labels set-merged) make it idempotent and loop-free. **Polling is the
   default**, webhooks an opt-in per install. Only a project's **primary** repo can be a tracker.
3. **Providers are plugins** behind one `TrackerProvider` protocol and an opaque `Credential`;
   GitHub first; a GitHub App is a different credential, not a different engine.
4. **Agents write through a policy**: eri-coding-mcp exposes ticket tools to space-bound (and
   project-bound) MCP tokens and forwards them to a brain-assist gateway that allows, asks for an
   approval (existing approvals, kind `tickets`, decided by the token's person) or denies, per
   space, configurable from the UI. eri-coding-mcp's owner gate becomes project membership with
   the code permission.
5. **Work in the morning brief** only for people who turned it on, read live with their current
   membership, never stored in personal memory.

## Consequences

- eri-brain-api grows a tickets router and four additive migrations (0007–0010); older images ignore
  the new tables. A project with tickets must be archived, not deleted.
- brain-assist gains the sync worker, the agent gateway and the hub aggregator; no forge token
  moves.
- The personal tool block and prompt stay byte-identical (no ticket tools there); work spaces get
  five more tools.
- Exporting a work ticket to GitHub is always an explicit act (privacy of public repos).
- We own a small sync engine. It is kept to issues, comments, labels, state and assignees;
  milestones, projects boards and custom fields stay out until a provider plugin needs them.
