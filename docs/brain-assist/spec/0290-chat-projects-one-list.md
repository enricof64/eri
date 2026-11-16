## 290. Chat projects: one list, always (2026-11-16, branch `fix/chat-projects-one-list`)

**Rule.** In ERI Chat (phone, desktop, web) the Projects list is ONE list with every project the person
can access (§78, §95.5, §95.10). A work space is a property of the project, shown as a small quiet
«Work» marker on its row; it is not a navigation mode. «Modalità Lavoro» (§131) is a lens of the
DASHBOARD only (tasks, tickets, CI): it never filters, regroups or picks the space of the chat.

**Contract.** With a work space the web chat lists projects with `GET /v1/history/spaces/projects` and no
`X-Brain-Space` (as `HistoryApi.projectsEverywhere` on Android); rows of work spaces carry `space`.
Opening a project of another space opens it in its own space (the request names it, nothing is
remembered). The route was already space-agnostic: the fix is client-only. Regression: the web chat
followed the lens (§131, `af924109`) and listed `/v1/history/projects` in that one space.

**Not done.** No data migration.
