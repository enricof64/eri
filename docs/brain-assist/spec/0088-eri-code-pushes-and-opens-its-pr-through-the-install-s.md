## 88. ERI Code pushes and opens its PR through the install's GitHub App, and «Collega GitHub» (2026-10-19, branch `feat/code-github-app`)

Builds on §72 (the App scaffold), §25.10 (draft PR at the end of a session) and §83.3 (an approved `git push` is done
by the runner). Modules: brain-assist `code/github_app.py`, `code/forges.py` (capabilities), `code/service.py`
(`request_pr`); code-runner `forges.py`, `sessions.py`, `config.py`; dashboard `tabs/github-app.js` +
`github-app-model.js` (new), `tabs/sistema.js`, `chat/code.js`, locales, nginx; Android `core:model`
(`CodeCapabilities.targets`). No new dependency. Off unless `GITHUB_APP_ENABLED=1` (as §72).

Why: a personal access token signs as a person, lives as long as they leave it and reaches everything they can. The App
signs as `<slug>[bot]`, is installed on the repositories its owner picks, and its tokens expire after one hour.

### 88.1 Permissions

The manifest now asks `contents: write` and `pull_requests: write` (plus `issues: write`, `metadata: read`). An App
created before with the older ones keeps working for the tracker sync; `GET /v1/code/github-app` says
`permissions_ok: false` (the App) or `installations[].permissions_ok: false` (an installation that has not accepted
them yet), and the card links to the App's permission page and to the installation's page on GitHub. A token asked
while an installation lacks them gets GitHub's 422 → `409 github_app.permissions`.

### 88.2 The token, at push and PR time

- `POST /v1/code/github-app/token {session_id, owner, repo}`, **code-runner only**: its bearer is the same
  `CODE_RUNNER_TOKEN` brain-assist uses to call it (constant-time compare; `401 github_app.runner_only` otherwise).
  Not proxied by nginx. It answers `{token, expires_at, login}` when:
  - the App is on and set up (`404 github_app.disabled`, `409 github_app.not_configured`);
  - the session exists and is not closed (`404 github_app.no_session`) and is a personal one
    (`403 github_app.space_session`: a work space pushes through its own connections, §55);
  - its owner set the App up or is an administrator (`403 github_app.not_for_owner`);
  - the App is installed on `owner/repo` (`GET /repos/{o}/{r}/installation`, `404 github_app.not_installed`).
- The token is minted for that call with `repositories: [repo]` and `permissions: {contents: write, pull_requests:
  write, metadata: read}`: one repository, nothing else. It is not cached by brain-assist and never logged (the log
  line names the repository and the session only).
- code-runner (`CODE_ASSIST_URL` set) asks for it when brain-assist sends no forge connection: in `_runner_push` (the
  approved in-session `git push` of a full-access session, §83.3) and in `finish(pr)` (§25.10). The token goes into
  the `Forge` of that call only: `GIT_CONFIG_*` env of the one `git push` process and the PR request header, as for
  every forge token; errors are redacted with it. The sandbox never sees it.
- **Fallback**: no answer, an error, or no App → the runner's `CODE_GITHUB_TOKEN_FILE` as before; neither →
  `ValueError` «no GitHub App installation covers o/r and no GitHub token is configured on the runner».
- The phone tap is unchanged: the token is asked only after the approval.

### 88.3 ERI Code's choice at the end of a session

`GET /v1/code/capabilities` (personal) adds the App to GitHub's connections as `{id: "app", label: "GitHub App",
login: "<slug>[bot]"}` when the caller may use it, and marks GitHub usable for `push`/`pr`. `POST
/v1/code/sessions/{id}/finish {action: pr, connection_id: "app"}` asks the same phone approval with no target: on
approval brain-assist calls the runner's finish without a forge and the runner asks for the token (§88.2). The App never
creates repositories: web and Android drop `id: "app"` from the targets of `publish`.

### 88.4 «Collega GitHub» (web)

Impostazioni → I miei collegamenti, under «ERI Code: GitHub e Forgejo», administrators only (the API answers 403/404
otherwise and the block is not drawn). Status: «App non creata» / «App creata, non installata» / «Installata su N
repo» (or «su tutti i repo»), each installation with its account and number of repositories. Buttons: «Crea l'app su
GitHub» (optional organisation), «Scegli i repo» (`<app>/installations/new`), «Gestisci» / «Accetta i nuovi
permessi» per installation, «Aggiorna i permessi» when the App's are older, «Aggiorna».

The manifest flow: `POST …/manifest {redirect_url: <this page>}` → the page keeps `state` in `sessionStorage` and posts
the manifest in a form to GitHub; GitHub sends the browser back with `?code=&state=`; the card recognises its own state,
removes both from the address bar and calls `…/convert`. The CSP's `form-action` is now `https://github.com` (it was
`'none'`): that form is the only one. nginx proxies `code/github-app` and `code/github-app/(manifest|convert)` only.

Android: the end-of-session choice shows the App (it is a connection like the others); the setup card is web only (the
manifest flow is a browser form post).

### 88.5 Tests

- brain-assist `tests/test_github_app.py`: the manifest's permissions and `permissions_ok`; a token for one repository
  (the body sent to GitHub), minted per call and absent from the logs; every refusal (no App, no or wrong bearer, a
  person's bearer, unknown/closed/space session, another owner, not installed, bad names); GitHub's 422; the card's
  status (repository count, permission pages, GitHub down); the App offered in capabilities for its owner only.
  `tests/test_code_forges.py`: a PR with `connection_id: "app"` (refused while the App is off; no forge in the
  approval nor in the runner call).
- code-runner `tests/test_sessions.py`: the approved push asks brain-assist (URL, bearer, session/owner/repo) and pushes
  with the App token, or with `CODE_GITHUB_TOKEN_FILE` when brain-assist says 404; the token is not in the agent's
  answer; `github_app_token` returns None without URL, on a network error or an empty answer.
- dashboard `tests/github-app.test.mjs`: states, pending permissions, the return recognised only for this browser's
  state, the URL cleaned, the App never a `publish` target, nginx (token route not proxied) and the CSP. Android
  `CodeApiTest`: the App is a PR target, not a publish one.

### 88.6 Production

brain-assist: `GITHUB_APP_ENABLED: "1"` (`MCP_SECRET_KEY` is already set for the connectors). code-runner:
`CODE_ASSIST_URL: http://brain-assist:8000` (both are on `librechat-network`; the bearer is the `CODE_RUNNER_TOKEN`
they already share). `CODE_GITHUB_TOKEN_FILE` stays optional, as a fallback. The setup page must be the https
dashboard (GitHub's redirect must be https). Then: «Crea l'app su GitHub» → GitHub «Create GitHub App» → back on the
card, «Scegli i repo» → GitHub: pick the repositories → Install.

