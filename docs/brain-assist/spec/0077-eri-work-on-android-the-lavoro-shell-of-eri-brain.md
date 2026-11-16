## 77. ERI Work on Android: the Lavoro shell of ERI Brain (2026-10-15, branch `feat/work-shell-android`)

[Design](../../design/work-phase2.md) §9 (project hub on Android), §12 PR 5; the approved «Lavoro» mockup. Modules: brain-assist
`spaces_gateway.py` (the apps' door, extended); Android `core:network` (`net/WorkApi.kt`, `work/Work.kt`, `work/WorkRules.kt`,
`nav/BrainRoute.kt`), `androidApp` (`ui/work/*`, `HomeScreen.kt`, `MainActivity.kt`, the `WorkLauncher` alias).

### 77.1 The apps' door to tickets and «my work» (brain-assist)

The apps speak only to brain-assist (§56.4). The same gateway now forwards, **with the app's own bearer token** and never
`X-Brain-Space`, the work routes of mem0-api:

| Route (`/v1/app/…`) | mem0-api |
|---|---|
| `GET me/work` | `/v1/me/work` (§59.2) |
| `GET spaces/{sid}/tickets` (`project, status, category, assignee, label, type, q, open, updated_since, limit, cursor`), `GET …/tickets/feed` (`after, limit, project, latest`; no long-poll) | §58.3, §59.2 |
| `POST spaces/{sid}/projects/{pid}/tickets`; `GET · PATCH · DELETE spaces/{sid}/tickets/{ref}`; `POST …/{ref}/transition`; `GET · POST …/{ref}/comments`; `PATCH · DELETE …/comments/{cid}`; `GET …/{ref}/events` | §58.3 |
| `GET spaces/{sid}/projects/{pid}/workflow`, `GET …/docs`, `GET …/docs/{id}` | §58.3, §61.1 |
| `GET · POST · DELETE spaces/{sid}/projects/{pid}/links` | §51.2, §62 |

- Only the documented query parameters pass (`as_user`, `user_id` and anything else are dropped); `Idempotency-Key` and
  `If-Match` pass when they are short and printable. Ids keep the §56.4 rule (no `/`, no `.`). Errors keep mem0-api's
  status and code.
- The hub, `…/code`, `…/links/check`, `…/tracker` and the attachments stay where they are (§61–§63, §68): they want the
  request **in** the space, so the app sends `X-Brain-Space` = the path's space on those calls only.

### 77.2 The Lavoro shell (ERI Brain)

With a work space active (§56.1) ERI Brain draws a dedicated shell instead of the personal pages; Personale brings the
personal shell back exactly as it was (its navigation state is kept; `ShellKind`, golden-tested).

- **Bar**: Oggi · Progetti · [ERI orb] · Ticket · Altro. The top bar has a mono kicker, the title, the space chip
  (switcher) and the avatar.
- **Oggi**: ERI's work brief (a summary of what is on screen: assigned, due soon, PRs to review, red CI — and «Chiedi a
  ERI»); «Assegnati a me» from `me/work` with due dates; «Da rivedere» (open non-draft PRs and red CI from each project's
  «Codice», §63, and tickets the person reported now in review); agent comments **held** for a person (§69) with
  «Pubblica»; the work agenda (ticket due dates; hidden when empty — work meetings come with a calendar work layer).
- **Progetti**: the space's projects (open tickets, a PR/CI chip from `…/code` for up to 12 projects with a repo, last
  activity), «Nuovo progetto». A project page has the tabs Panoramica (status, counts, latest decisions, activity),
  Ticket (board + «Nuovo ticket»), Codice (primary/mirror repos, PRs, CI, ERI Code sessions, «Apri sessione sul repo
  principale» → ERI Chat's Code in the space), Note and Documenti (the linked folders, §62: count / «Apri sul web» /
  link one; `not_configured` → «Collega Nextcloud a Lavoro»), Chat (the project's chats, opened in ERI Chat) and Membri.
  Every section of the hub fails on its own (one quiet line).
- **ERI**: project picker, Condivisa/Privata, a composer; the conversation continues in ERI Chat inside the space
  (`brain://chat?space=&project=&visibility=` + the draft as `EXTRA_TEXT`), the project's recent chats one tap away.
- **Ticket**: Miei · Tutti i progetti · Board; a sheet to create (project, title, body, type, priority, assign to me, due;
  one `Idempotency-Key` per sheet), edit (only the changed fields, with the version read: a stale one is `409
  tickets.conflict`, the newest ticket is reloaded and the person told), move between statuses (the project's workflow),
  and comment. Error codes are said in words (`conflict`, `forbidden`, `not_found`, `project_archived`, `bad_assignee`…).
- **Altro**: members and invitations (Sistema → Spazi opened on the space), GitHub/Forgejo (linked connections, each
  project's tracker state and webhook status, §68, §70 — never a secret), linked folders, agents and approvals (held
  comments), calendar layer, Lavoro settings, «Torna a Personale».
- **Deep links**: `brain://work/<space>/tickets/<id>` and `brain://work/tickets/<id>?space=` (§59.3, §71.2) switch to the
  space and open the ticket.
- **«ERI Work» launcher**: an `activity-alias` of ERI Brain with its own label and lilac icon; launched from it, the app
  opens in the last work space used by the active profile on this device (else its first work space; with none, plain
  ERI Brain). Only space ids are stored.

Nothing of a work space is cached on the device (the screen's state lives in memory only).

### 77.3 Tests

- brain-assist `tests/test_work_gateway.py`: «my work» and tickets with each person's own token and no space header;
  only documented filters forwarded; create / edit / comment / transition with `Idempotency-Key` and `If-Match`; a
  conflict keeps its code and a malformed header is dropped; a second person gets their own refusal; docs, links, held
  comments (forwarded since §69); refs cannot escape the API; no bearer, no forward.
- Android `core:network` `WorkTest` (due days, board, assigned across spaces, error words, repos and folders, a hub with
  failed sections, the work deep links, the client's space header only on hub calls and a PATCH without nulls);
  `androidApp` `WorkShellTest` (the personal shell unless a work space is active, the personal bar unchanged, work
  navigation and Back, the launcher's space).

