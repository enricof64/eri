## 89. «Connetti GitHub»: one GitHub App for everyone — ERI Chat, Lavoro and ERI Code (2026-10-19, branch `feat/github-connect`)

Builds on §72 (the App scaffold), §88 (ERI Code through the App), §54.7/§55 (a work space's connections), §68–§70
(tracker sync and webhooks). Modules: brain-assist `code/github_users.py` (new), `code/github_app.py`,
`code/forges.py`, `tools/github.py` (new), `tickets/sync/engine.py`, `tickets/sync/hooks.py`, the `forges.ready`
call before every token use (`service.py`, `routes.py`, `forge_view.py`, `forks.py`, `repo_inventory.py`),
`orchestrator.py`. No new dependency. Design: `docs/design/github-app.md` §7.

Why: on a public, multi-user instance GitHub must work like Vercel or Linear — tap «Connetti GitHub», sign in on
GitHub, pick all or some repositories, come back, done. Nobody pastes a token, nobody creates an App.

### 89.1 The operator's App (env)

`GITHUB_APP_ID` + `GITHUB_APP_PRIVATE_KEY_FILE` (or `GITHUB_APP_PRIVATE_KEY`) configure an existing App, and that is
the opt-in (`GITHUB_APP_ENABLED` is not needed). With `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`,
`GITHUB_APP_CLIENT_SECRET(_FILE)`, `GITHUB_APP_WEBHOOK_SECRET(_FILE)`, `GITHUB_APP_CALLBACK_URL` (the dashboard's
https address, registered as the App's Callback URL and Setup URL), optional `GITHUB_APP_OWNER`. Secrets are read from
the env/mounted file for the one call that needs them, never stored nor logged. The env App wins over a manifest one:
`POST /v1/code/github-app/manifest` answers `409 github_app.exists`, `DELETE /v1/code/github-app` `409
github_app.env`; the admin card shows `app.source: "env"`. The manifest flow (§72, §88) stays for self-hosters and now
also registers `callback_urls`/`setup_url` (the setup page) with `setup_on_update`, so «Connetti GitHub» works there
too; the page is kept as `app.callback_url`.

### 89.2 The person's connection — `/v1/github`

Every person, in their personal profile (`409 github.personal_only` in a work space, `403 github.person_only` for a
service token or a shared conversation). Not only administrators, not only `CODE_OWNERS`.

| Route | What |
|---|---|
| `GET /v1/github` | `{available, connected, login, broken, installations: [{id, account, account_type, repository_selection, manage_url}], install_url, app, can_connect, error}`. Re-reads the installations from GitHub with the person's token; GitHub down → `error`, never an error answer. |
| `POST /v1/github/connect` | `{url, state, install_url}`: GitHub's sign-in (`/login/oauth/authorize?client_id&redirect_uri&state`). `409 github.unavailable` when the install cannot offer it (no App, no client id/secret, no https callback, no `MCP_SECRET_KEY`). |
| `POST /v1/github/callback {code, state}` | **dashboard session only** (`web:<user>`, `403 github.web_only`): an agent holding one of the person's tokens cannot link a GitHub account of its choosing. The state is random, prefixed `gh1.`, single use, 10 minutes, and the caller's own (`403 github.bad_state`). Exchanges the code (`409 github.oauth` when GitHub refuses), reads `/user`, saves, returns the status plus `next: install_url` when the person reaches no installation yet. |
| `POST /v1/github/sync` | the status, after GitHub's Setup redirect (`?installation_id=&setup_action=`): the ids in that URL are never trusted, only `/user/installations` with the person's token. |
| `DELETE /v1/github` | «Disconnetti»: `DELETE /applications/{client_id}/grant` (Basic client id/secret) revokes every token of the person for the App, then everything here goes: tokens, installations, their ERI Code connection and its links into work spaces (audited). `{connected: false, revoked}`. The installations stay on GitHub (their account's or organisation's). |

Tokens: the user-to-server token (`ghu_…`, 8 h) and its refresh token (6 months) are stored **encrypted**
(`MCP_SECRET_KEY`, `github_app.sqlite` → `gh_users`), never returned, logged or put in a URL. A token within 10
minutes of its expiry is refreshed before use, one refresh per person at a time (refresh tokens are single use). A
refused refresh (revoked, reused) marks the connection `broken` (`connected: false, broken: "refresh_refused"`): the
card asks to connect again. Apps that issue non-expiring tokens work too (no expiry stored).

### 89.3 Which token for what

| Action | Token | Shows on GitHub as |
|---|---|---|
| ERI Code, personal session: push, draft PR, clone, repository list | the person's user token | «alice via <App>» |
| ERI Chat (`github_*` tools) | personal space: the person's user token; work space: only the space's linked installation | — (read only) |
| A work space: tracker sync, ERI Code work sessions, the project's «Codice» view | an installation token of an installation **linked to that space** | `<slug>[bot]` |

Why: what a person asks is done as them (attribution, and GitHub never lets ERI see more than they can); what a
space runs for its team keeps working when one person leaves, and never borrows a member's personal access.

### 89.4 ERI Code

- The person's connection is one of their ERI Code connections (`code_connections.kind = "app_user"`, label
  «GitHub», no token in the row: `forges.token_of` reads it from `gh_users`). So clone, «Apri PR», the repository
  inventory and «use this connection in a work space» (§54.7) take it like a pasted token. It cannot be deleted
  there (`409 code.connection_app`), nor create repositories (`create_repo` false, `422 code.connection_app_publish`).
  `GET /v1/code/connections` marks it `{kind: "app_user", app: true}`.
- `forges.ready(conn)` runs before every `token_of`/`forge_for`: refreshes the user token or mints the installation's.
  App tokens authenticate git as `x-access-token`.
- `POST /v1/code/github-app/token` (code-runner, §88.2) now answers, for a **personal** session, with the owner's
  own user token when they connected GitHub (`login` = their GitHub login), else the App as in §88. For a **work**
  session it no longer refuses outright: it mints a repository-scoped installation token **only** if the installation
  covering `owner/repo` is linked to the session's space (`403 github_app.space_session` otherwise). A member's
  personal connection is never used for a work session.

### 89.5 Work spaces: linking an installation

- `GET /v1/github/spaces/{space_id}`: `{installations: [{id, installation_id, account, login, linked_by, created}],
  available: [<the caller's own installations not linked yet>], can_manage}` (members see the list; `available` only
  for owners/admins).
- `POST /v1/github/spaces/{space_id}/installations {installation_id}`: a space owner/admin, from the dashboard, who
  reaches that installation on GitHub **right now** (`/user/installations` with their token; `403
  github.not_your_installation`). `409 github.already_linked`. Stored as a space connection (`kind =
  "app_installation"`, `login: "<slug>[bot]"`), audited `github.link`.
- `DELETE /v1/github/spaces/{space_id}/installations/{installation_id}`: who linked it, or an owner/admin. Audited.
- Tracker sync: `meta.connection_id` may be `app:<installation id>` (§72) — now **only if that installation is linked
  to the tracker's space** (`app_not_linked` otherwise; before, any space could name any installation) — or the id of
  the space connection above.

### 89.6 ERI Chat: `github_repos`, `github_issues`, `github_issue`

Read only: the repositories shared with the App, the issues/PRs of a repository (list or GitHub search, state, type,
limit ≤ 30), one issue/PR with its text, the PR's branches and size, the last 10 comments. Personal space: offered to a person
who connected GitHub, with their token. Work space: offered only when the space has a linked installation, and only
that installation is used — a member's personal GitHub never feeds a work-space conversation. For chat clients (no closed channel profile),
after the ticket tools: everyone else's tool block is byte-identical. Results are external text, wrapped as
untrusted (§39). Not connected → the tool says to tap «Connetti GitHub» in Impostazioni → GitHub.

### 89.7 The App's webhook

`POST /hooks/github/app` on the webhook-only listener (§70), which now also starts when the App has a webhook secret
and `TICKETS_WEBHOOK_BASE_URL` is set. Same door: HMAC-SHA256 with the App's webhook secret, 1 MiB, rate-limited,
deliveries deduplicated (last 2000 in memory), payload used as a trigger only (ids, never text):

- `installation.deleted` → unlinked from every space (audited), forgotten from people's lists, cached token dropped;
  `suspend` → cached token dropped;
- `installation_repositories` → cached token dropped (the next one sees the new repository list);
- `github_app_authorization.revoked` → the person (by GitHub user id) is disconnected here;
- `issues`/`issue_comment`/`label`/`pull_request` → the trackers syncing through that installation and that
  repository are due now (as §70).

### 89.8 Security notes

- Least privilege: the App asks `contents`, `pull_requests`, `issues` (write), `metadata` (read); no administration,
  no members, no secrets. ERI Code's installation tokens are scoped to one repository (§88.2).
- Full access is unchanged: an ERI Code push or PR still needs the phone tap (§83.3, §25.10); the token is asked
  after it.
- Every GitHub error answer carries a code, never a token; `github_app.sqlite` and the code store hold only
  ciphertext for tokens.

### 89.9 Tests

brain-assist `tests/test_github_connect.py`: the env App (no manifest, no delete, no secret in the card); unavailable
without the OAuth half; the sign-in for a non-administrator, the URL, a state brought back by another person, the
bearer refused, a refused code, single use, expiry, `next` with no installation; tokens encrypted in SQLite and absent
from answers and logs; the ERI Code row without a token copy and `x-access-token`; refresh, a refused refresh →
broken → `github.reconnect`; «Disconnetti» (Basic auth, the body, everything forgotten, the row not deletable as a
PAT); the runner token for a personal session = the person's, for a work session only through the space's linked
installation (scoped body); linking (not connected, not hers, not the dashboard, a member, twice, unlink rights); the
tracker refused until linked, then by `app:<id>` and by connection id; the webhook (bad signature, uninstall,
revoked, replay, off without a secret); the chat tools (offered only to who connected, not to a closed profile; the
lines; the person's token; bad repo; not connected). `tests/test_github_app.py`: `app:<id>` needs the link.

### 89.10 Web: Impostazioni → I miei collegamenti → «GitHub»

Dashboard `tabs/github-connect.js` + `github-connect-model.js` (new), `github-return.js` (new, boot), `tabs/sistema.js`,
`tabs/spazi.js`, `tabs/code-forges.js`, `chat/code.js`, locales, nginx.

- The card is first in «I miei collegamenti», for every person (drawn only when `available`). States: «Non
  collegato» → «Connetti GitHub»; «Collegato come @login» with each installation (account · tutti i repo / repo scelti,
  «Gestisci repo» → GitHub's installation page), «Aggiungi account o org», «Aggiorna», «Disconnetti» (confirmed);
  «nessun repo condiviso» → «Scegli i repo»; «Collegamento scaduto» → «Ricollega». Without the dashboard session
  (`can_connect: false`, e.g. the LAN port) it says to open the settings in the browser.
- The return: at boot, before any section loads, `?code=&state=gh1.…` (sign-in) or `?installation_id=&setup_action=`
  (GitHub's Setup redirect) move to `sessionStorage`, the address bar is cleaned and Impostazioni → I miei collegamenti
  opens; the card then posts `callback` (or `sync`) with the person's session, and follows `next` to GitHub's
  «Install» page when there is no installation yet. A `code` with any other state (the admin's manifest return, §88.4)
  is left to its card. No network at boot.
- ERI Code's «GitHub e Forgejo» card shows the person's connection «via Connetti GitHub», with «Prova» and without
  «Rimuovi»; the end-of-session choice never offers it for «Pubblica» (`app: true`).
- A work space's page (Spazi, owners/admins): a «GitHub» block lists the installations linked to the space
  («Scollega») and the person's own installations to «Collega»; with none, it points to Impostazioni → GitHub.
  Installation rows are no longer listed among the space's pasted-token connections.
- nginx proxies `github`, `github/(connect|callback|sync)`, `github/spaces/ws_…(/installations(/<id>)?)?` only.
- Tests: `tests/github-connect.test.mjs` (the return recognised only for our state, cleaned URL, card states, labels,
  space rows, not a publish target, nginx routes, the boot hook before `loadUsers` with no network).

### 89.11 Android: Profili → «GitHub»

`core:network` `GithubApi` (new: `status`, `connect`, `sync`, `disconnect`), `core:model` `CodeConnection.app`,
androidApp `ui/profile/GithubCard.kt` (new) in the profile sheet after «Skill di ERI». The card shows «Collegato come
@login» with each installation (tutti i repo / repo scelti, «Gestisci repo»), or «Connetti GitHub» / «Ricollega»;
«Scegli i repo» / «Aggiungi account»; «Disconnetti» (confirmed). «Connetti GitHub» opens GitHub's sign-in in the
**browser** (never a WebView). The return lands on the dashboard (GitHub's Callback URL), which finishes it with the
person's web session — a phone token cannot (§89.2, by design) — and the card re-reads the state when the app comes
back to the foreground. No https app link is registered for the callback: the apps have none today, and the
dashboard's session is what binds the sign-in to the person. Hidden when the server does not offer it. The end-of-session
choice never offers an `app: true` connection for «Pubblica». Tests: `GithubApiTest` (decode, routes and methods, the
error code), `CodeApiTest` (`app: true` is a PR target, not a publish one).

