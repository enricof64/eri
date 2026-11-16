## 80. ERI Work on the web: the Lavoro shell of the dashboard (2026-10-15, branch `feat/web-work-shell`)

Client of §58–§71; no server change. In a work space the dashboard is the approved «Lavoro» shell in the redesign's
language. Personal is unchanged (`tests/shell.test.mjs` pins it item by item).

- **Navigation** (`js/shell-model.js`): Oggi Lavoro (`lavoro`), Progetti (`progetti`), Ticket (`ticket`), Chat, Altro
  (`altro`), then Cerca, Memorie, Documenti, Journal, Sessioni. Mobile bar: Oggi · Progetti · ERI · Ticket · Altro; the
  «Altro» sheet holds Lavoro's sections and «Torna a Personale». A section that does not exist in the active space lands
  on its Oggi (Oggi Lavoro in a work space, Oggi in Personal).
- **Oggi Lavoro**: a one-line brief counted from `GET /v1/me/work` (no LLM), «Chiedi a ERI», the `work_in_brief` switch
  (`PUT /v1/agenda/prefs`); «Assegnati a me» with due dates; PRs to review and CI from each project's `…/code` (three at a
  time, at most eight projects; the person's own PRs left out through the space's identities); held agent comments with
  «Pubblica» (`/v1/spaces/{sid}/sync/held`, `…/comments/{cid}/publish`).
- **Progetti** and the **project page** (Panoramica, Ticket, Codice, Note, Documenti, Chat, Membri): the hub (§61.3), the
  project's tickets with its workflow (list and board), the code section (§63) and the tracker (§68.3), the folder checks
  (§62; `not_configured` → «Collega Nextcloud a Lavoro»), the project's members (§49.2).
- **Ticket**: Miei / Tutti / Board across projects (`assignee=me`, `open`, `project`, `q`). A drawer edits a ticket with
  the version read (409 → reload), moves it with `transition`, comments, uploads, downloads (fetch with `X-Brain-Space`,
  then a blob: a link cannot send the header) and deletes attachments, deletes the ticket — each as the `can` flags allow.
  «Nuovo ticket» sends an `Idempotency-Key` and `export: true` for «Pubblica su GitHub» on a project with a tracker.
- **Altro**: members and invitations (Sistema → Spazi's code for one space), GitHub e Forgejo (the space's connections;
  per tracker: sync state, import with its preview, webhook status `configured/installed/deliveries/last_delivery`,
  create / test / remove, the manual URL and secret shown once), «Account collegati» (§68.3 identities), linked folders,
  the agents' policy (§66.3), the person's work settings, «Torna a Personale».
- **nginx** (`/assist/` allowlist, quoted regex) adds only `app/spaces/ws_…/(agent-policy | projects/pr_…/(hub | code |
  links/check | tracker[/preview|/import|/webhook[/test]]) | tickets/<ref>/attachments | attachments/ta_…)`. The rest of
  `/v1/app/spaces` (the apps' bearer-only door, §56.4) stays closed; mem0-api is reached through `/api/` with the path's
  space as `X-Brain-Space`.
- **Tests**: `tests/work.test.mjs` (navigation and landing, due dates, sorting, board, edit patch with version, repos
  primary/mirror, CI and PRs to review, tracker and webhook states, policy body, folder refs, activity lines),
  `tests/spaces.test.mjs` (the allowlist: allowed paths and refused ones), `tests/shell.test.mjs` (personal unchanged).

