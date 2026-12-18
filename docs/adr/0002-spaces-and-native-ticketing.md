# ADR 0002 — One harness, spaces, native ticketing with bring-your-own-tool plugins

- Status: **accepted** (2026-10-14); implementation started with Phase 1 PR 1 (SPEC §46)
- Amended by: [ADR 0003](0003-work-tickets-in-postgres-and-sync.md) (decision 3, where native tickets live) and [ADR 0008](0008-the-project-is-the-unit.md) (the space switcher)
- Design: [`docs/design/spaces-and-work.md`](../design/spaces-and-work.md)

## Context

The owner wants to use Second Brain for work as well as for private life: projects with
repositories (or none), chats, documents, decisions, tickets, automations that let ERI Code or an
external Claude Code work on tickets, external collaborators, and later other people's Second
Brain servers. Private data must never leak into work, and the product must stay multi-user and
releasable under MIT.

Today the stack has one implicit world per person (self + household groups + reader grants),
three unrelated notions of «project» (ERI Chat folders, the eri-brain-api `projects` registry with the
coding journal, ERI Code's catalog/graph slug), owner-only gates on the code tools, and no
tracker.

## Options considered

| | Separate «Work» deployment | Work as another household-style shared account | **Spaces in one harness** |
|---|---|---|---|
| Ops | a second stack, second set of tokens and apps | none | none |
| Isolation | total | **none**: shared accounts are merged into every token's scope (`merge_scopes`) | explicit: work scopes are resolved only when that space is active |
| Roles | — | member only | owner / admin / member / guest / service |
| Reuse of ERI Code, codegraph, agentmemory, journal | duplicated | partial | full (the project slug already joins them) |

Tracker: embedding an OSS tracker (Plane, OpenProject, Redmine, Taiga, Huly, Leantime, Kanboard,
Forgejo issues) was weighed against a native store. Copyleft licences (AGPL/GPL/EPL) sit badly
with an MIT product that would ship them as a component, and every option brings its own service,
user directory and permission model that would have to be kept in sync with spaces, broker
identities, approvals and untrusted-content handling.

## Decision

1. **One harness, spaces.** Every request acts in one space (personal or work), selected by the
   client and verified against memberships. The personal space is exactly today's behaviour.
   Work spaces are registry scopes (`kind = work`) that are **never** merged implicitly.
2. **Projects are first-class containers** in a space with optional attachments (repos 0..n,
   tracker, folders, calendar); they absorb the three existing notions of project and reuse ERI
   Code, the code graph, agentmemory and the coding journal by their common slug. A repo
   attachment is `primary` or `mirror` (GitHub wins when a codebase is on both GitHub and
   Forgejo; Forgejo-only repos are primary); only primaries are synced and written to.
   One «Lavoro» space holds all of a person's work; more work spaces are optional.
   Project chats are shared with the project's members by default (read, continue, act);
   moving a project moves and re-links everything tagged with it.
3. **Native ticketing** in brain-assist behind a `TicketStore`, with REST, ERI tools, MCP tools
   (in eri-coding-mcp) and an event log; external trackers are **sync plugins**
   (`TrackerProvider`), GitHub Issues first — the same «optional integration» stance as Vikunja in
   ADR 0001.
4. **Automations extend schedules** (§20) and run ERI Code under existing approvals.
5. **People**: *members* (existing accounts, invited to a whole space or to selected projects)
   and *guests* (external, restricted Pocket ID accounts with per-invite limits); **federation**
   later with server-signed JWS reusing the broker's Ed25519 identity.
6. **Server administrator access** to work spaces is an install-wide setting
   (`spaces.admin_read_all`): on by default for a single-owner install, every read audited and
   visible to space owners; off for multi-tenant installs (then break-glass only).

## Consequences

- Every store gains a nullable `space_id`; no existing row needs rewriting; rollback is a flag
  or the previous image.
- Whether the server administrator reads work-space content is a visible, audited install
  setting instead of an implicit capability; on a multi-tenant install it is turned off.
- Skills get a scope (`personal` / `work` / `everywhere`) so the skills block of each space is
  still a pure function of the person's settings (prompt cache unchanged within a space).
- Turn assembly gets a second principal constructor (`space_principal`) mirroring
  `shared_principal`; the tool block stays byte-identical across spaces for the prompt cache.
- One new unauthenticated route (`/hooks/github/<id>`, HMAC-verified) in Phase 3; polling works
  without it.
- We own a small tracker. Its scope is kept deliberately narrow (no sprints, no time tracking);
  teams that need more connect their own tracker through a plugin.
