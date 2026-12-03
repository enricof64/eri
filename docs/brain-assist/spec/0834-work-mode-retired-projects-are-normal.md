## 834. ERI Work and Work mode retired: Progetti is a normal section (2026-12-03, branch `remove-work`)

The owner decided (2026-12-03) that «ERI Work» and «Modalità Lavoro» disappear as a separate world: the toggle, the lens, the Work shell on every client and the second Android launcher icon go. Projects, tickets, boards, ERI Code sessions, maps, files, architecture, wiki, sharing and invitations stay exactly as they are, in the normal navigation. A future team product is a separate design and is not started here; nothing is renamed to «Team».

This section **supersedes** the lens and launcher parts of §77 (ERI Work on Android, the `WorkLauncher` alias), §131 (the per-device «Modalità Lavoro»), §290 (the web lens), §620 (the Lavoro shell on iOS/Android) and §681 (the iOS lens). Those sections stay as history; their data model, routes and rules for projects and tickets still hold.

### 834.1 Contract

**What is removed (UI chrome only)**
- Web dashboard: the sidebar and «Altro»-sheet toggle, the amber `LAVORO` pill and `html[data-space=work]`, the work-first navigation (`WORK_NAV`, `BOTTOM_WORK`), the «Work mode at start» row of Impostazioni → Chat, the localStorage key `sb-work-mode` (cleared at boot), the i18n keys `app.lens.label|on|exit`, `nav.group.lavoro`, `tab.sistema.chatprefs.work_mode_*`.
- Android ERI Brain: the `activity-alias` `.WorkLauncher` («ERI Work» second launcher icon, lilac `ic_work_launcher*`), `WorkLauncher`, `WorkLens`/`WorkLensStore`/`ShellKind`, `WorkLensToggle`, the Work bottom bar and its ERI tab (`WorkEri`), the «personal sections inside Work» and «back to Personal» rows.
- iOS (shared KMP, `BrainShell`): the lens branch of the shell and the lens switch of Oggi's top bar. Not compiled or run: there is no Mac (§834.3).

**What stays reachable (no feature lost)**

| Feature | Where it lives now |
|---|---|
| Projects list, project page (Panoramica, Ticket, Codice, File, Architettura, Mappe, Note, Documenti, Chat, Membri, Wiki) | web: sidebar «Progetti»; Android and iOS ERI Brain: «Altro» → Progetti → Progetti; ERI Chat's project page keeps its «Project in ERI Brain» row |
| Cross-project tickets, ticket sheet, new ticket | web: sidebar «Progetti» → Ticket; apps: Progetti → Ticket |
| Agent board (what each agent works on, SPEC §427) | web: sidebar «Progetti» → Agent board (the board links still open it) |
| Day across projects (assigned to me, PRs to review, held agent comments, `work_in_brief`) | web: «Panoramica» (id `lavoro`) in the Progetti group; apps: Progetti → Panoramica. **Follow-up (owner decision 03/12):** this page goes away and becomes a «Projects» widget of a customizable Today (per-person list of enabled widgets, off by default); no such mechanism exists yet, so the page stays until it does |
| Members and invitations, forges, accounts, linked folders, agents and approvals, space settings, the space's memories and journal | web: «Gestione» (id `altro`) and its tiles on mobile; apps: Progetti → Gestione |
| Project sharing and invitations | unchanged: Progetti (members), ERI Chat «Condividi» |
| Deep links `brain://work/<space>/tickets|projects/<id>`, `?space=&project=` | still parsed; they open the Progetti section on the right ticket/project |
| Boards (`lavagna-agente`, project board), ERI Code sessions, wiki | unchanged: reached from the project page |

Capabilities still follow what is connected to the project (§98, `ProjectCapabilities`): no code base, no maps.

**Compatibility (nothing to migrate, nothing renamed)**
- Server: no route, table, header or field is removed or renamed. `work_mode` in `/v1/app/chat/prefs` is still accepted and returned (installed apps send and read it); no current client uses it. Spaces stay `kind: "work"` with `ws_…` ids; `brain_projects`, `brain_tickets`, `work_project_invites`, `brain_project_members` and `/v1/app/spaces/*` are unchanged. Only two English error texts and comments were reworded.
- Web: the section ids `lavoro`, `progetti`, `ticket`, `altro`, `lavagna-agente` and the keys `sb-tab`, `sb-work-project`, `sb-work-tickets` are unchanged (stored state and old links keep working); a stored section of the project area with no work space lands on Oggi.
- Android: `BrainRoute.WorkTicket/WorkProject`, the Kotlin package `brainshell.work` and the `Work*` type names are kept. The old `work-lens.v1` preference is never read again (a few bytes left in the app's preferences).
- Installed apps: the «ERI Work» icon was an alias of the ERI Brain APK, not an app. After the update the icon disappears; a home-screen shortcut pinned from it stops working. Older ERI Brain APKs keep their Work shell and keep working against the new server.

**Not done on purpose (owner decision 03/12):** the personal/work data wall disappears from the UI and the concept (data is personal, family, or shared per project) but the server-side isolation is untouched tonight: `SPACE_TOOLS`, the `w-` memory scopes, `tickets.work_only`, spaces and their stored data keep working. Removing the fence is a separate, tested change (see the census).

### 834.2 Tests and what is verified

- Dashboard (`node --test mem0-dashboard/tests/*.test.mjs`): `work.test.mjs` pins the sidebar group, the reachability of every project section (sidebar, bar, sheet, the six administration tiles), the graceful degradation of old state (`sb-tab`, `sb-work-mode`, `work_mode`), and that no toggle code is left; `shell.test.mjs`, `spaces.test.mjs`, `chat-prefs-model.test.mjs` updated.
- Kotlin (`:core:network:testDebugUnitTest`, `:core:brainshell:testDebugUnitTest`): `ProjectsAccessTest` (when Progetti exists, how a link opens or is refused), `SecondBrainSpacesTest` (the Progetti tile only with a work space), `ProjectsEnvTest`, `WorkShellTest`.
- i18n: `scripts/i18n-import.mjs`, `i18n-generate.mjs --check`, `i18n-check.mjs`, `i18n-lint.mjs`.
- Not verified: iOS (no Mac); a run of the Android app on a device or emulator.
