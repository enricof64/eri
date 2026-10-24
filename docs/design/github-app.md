# GitHub App for Second Brain (design + scaffold)

Status: **production-ready path** (SPEC §89): one operator-owned App configured through env, «Connetti GitHub» for
every person. The self-hosted manifest flow (SPEC §72, §88) stays, opt-in with `GITHUB_APP_ENABLED=1`. Context: work-phase2 §6.8 and PR 13 of
its plan: an App before the public release, so that nobody needs to paste a personal access token (PAT).

## 1. Why an App

| | PAT (today) | GitHub App |
|---|---|---|
| Who writes | the person who made the token | `<slug>[bot]` |
| Lifetime | what the person chose (often «no expiry») | installation tokens: **1 hour**, minted when needed, never stored |
| Scope | everything the person can reach (classic) or a list (fine-grained) | only the repositories the App is installed on, only the permissions it asks for |
| Leaves with the person | yes: their token, their access | no: the App is the organisation's |
| Webhooks | one per repository, created with admin rights | one for the whole App |

## 2. Setup: the manifest flow

1. An **administrator** opens Sistema → GitHub App. The app calls `POST /v1/code/github-app/manifest {redirect_url, org?, name?}`.
2. The server answers with the manifest and `post_url`. The page posts a form (one field, `manifest`) to `post_url`.
   That URL is `https://github.com/settings/apps/new?state=…`, or the organisation's equivalent when `org` is given.
3. GitHub asks the person to confirm, creates the App, and redirects the browser to `redirect_url?code=…&state=…`.
4. The page calls `POST /v1/code/github-app/convert {code, state}`. The server checks that the state is unexpired,
   single-use and the same person's, then exchanges the code
   (`POST /app-manifests/{code}/conversions`, valid one hour, once). It stores the App id, slug, client id and owner,
   plus the **private key, webhook secret and client secret encrypted** (`MCP_SECRET_KEY`) in `github_app.sqlite`.
   They are never returned.
5. The administrator installs the App on the organisation or the repositories (on GitHub). `GET /v1/code/github-app/installations`
   lists the installations with their `connection_id` (`app:<id>`).

Manifest: private (`public: false`); permissions `issues: write`, `metadata: read`, `pull_requests: write`,
`contents: write` (the last two for ERI Code, SPEC §88); events `issues`, `issue_comment`, `label`, `pull_request`. The webhook is active only when this install
has tracker webhooks on (SPEC §70), at `<TICKETS_WEBHOOK_BASE_URL>/hooks/github/app`.

## 3. Tokens

- **App JWT**: RS256, `iat` = now − 60 s (clock skew), `exp` = now + 9 min, `iss` = App id. It is signed with
  `cryptography`, which is already a dependency (no new package).
- **Installation token**: `POST /app/installations/{id}/access_tokens` with the JWT. It is kept in memory and reused
  until 5 minutes before `expires_at`, then minted again. It is never written anywhere.

## 4. What uses it now

ERI Code's push and draft PR (SPEC §88), and the tracker sync. A tracker link whose `meta.connection_id` is `app:<installation id>` syncs with an installation token
instead of a PAT (`engine.resolve_async`). Everything else is unchanged: the provider, the mapping, the outbox and the
pacing. Outbound comments are written as `<slug>[bot]`, so every comment carries the «**Name** (via Second Brain):» line.

## 5. Next steps (not in the scaffold)

1. ~~**The App's single webhook**~~ — done in SPEC §89.7 (`POST /hooks/github/app`).
2. ~~**Linking an installation to a space**~~ — done in SPEC §89.5; `app:<id>` now requires the link.
3. ~~**ERI Code** pushes and PRs through the App~~ — done in SPEC §88: code-runner asks brain-assist
   (`POST /v1/code/github-app/token`, its own bearer) for a token scoped to the session's one repository at push/PR
   time; «Collega GitHub» in the web settings creates the App and links to the repository choice.
4. **Per-space Apps** (an organisation that wants its own App): the store is single-App today, and the table has room for more.
5. Removal: deleting the App on GitHub is the owner's action. `DELETE /v1/code/github-app` only forgets the local
   credentials.

## 6. Risks

- The private key is the App's identity. It is stored encrypted with the same key as the connector secrets, so a
  leak of `MCP_SECRET_KEY` together with the data volume exposes it, exactly as it would expose the PATs today. Rotating
  it means generating a new key on GitHub; a later step adds an upload route for it.
- Installation tokens live 1 h in memory. A revoked installation fails at the next mint (`github_app.rejected`), and the
  tracker pauses with that code.

## 7. Production: one App for everyone (SPEC §89)

### 7.1 The flow a person sees

1. Impostazioni → **GitHub** → «Connetti GitHub». The browser goes to GitHub's sign-in for the App
   (`/login/oauth/authorize`, with a `state` bound to this person, 10 minutes, single use).
2. GitHub asks to authorize the App (the first time only) and comes back to the dashboard with `?code=&state=`.
   The dashboard (the person's session, never a bearer token) posts them to `POST /v1/github/callback`.
3. If the person reaches no installation yet, the answer carries `next` and the dashboard goes on to the App's
   «Install» page: they pick their account or organisation and **all or some repositories**. GitHub's Setup redirect
   brings them back (`?installation_id=&setup_action=install`); the dashboard calls `POST /v1/github/sync`.
4. The card shows «Connesso come @login», the installations (account, all/selected repositories), «Gestisci repo»
   (GitHub's installation page) and «Disconnetti».

Android: «Connetti GitHub» opens the same GitHub page in the browser; the return lands on the dashboard, which
finishes it (the person signs in there if needed); back in the app, the screen refreshes on resume.

### 7.2 Tokens: who acts

| Action | Token |
|---|---|
| A person's own request (ERI Code personal push/PR, ERI Chat reads) | user-to-server (`ghu_`, 8 h + refresh) — «alice via App» |
| A work space's team action (tracker sync, work sessions) | installation token of an installation linked to the space — `<slug>[bot]` |

Rationale: attribution and least visibility for a person (GitHub intersects the person's access with the App's);
continuity for a team (the space does not depend on one member's account).

### 7.3 One-time operator setup

1. GitHub → Settings (yours or the organisation's) → Developer settings → **GitHub Apps → New GitHub App**.
   - Name (e.g. «ERI Brain»), Homepage URL: the dashboard.
   - **Callback URL**: the dashboard's https address (e.g. `https://brain.example.org/`). Leave «Expire user
     authorization tokens» **on**. Leave «Request user authorization (OAuth) during installation» **off**.
   - **Setup URL**: the same address; tick «Redirect on update».
   - **Webhook**: active, URL `<TICKETS_WEBHOOK_BASE_URL>/hooks/github/app`, a random secret.
   - **Repository permissions**: Contents *Read and write*, Pull requests *Read and write*, Issues *Read and write*,
     Metadata *Read*. Nothing else. Events: Issues, Issue comment, Label, Pull request.
   - «Where can this GitHub App be installed?»: **Any account** for a public instance.
2. After «Create»: note the **App ID**, the **Client ID** and the URL name (**slug**); «Generate a new client
   secret»; «Generate a private key» (a `.pem` download).
3. On the server (brain-assist's env, secrets as mounted files):
   `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_PRIVATE_KEY_FILE`,
   `GITHUB_APP_CLIENT_SECRET_FILE`, `GITHUB_APP_WEBHOOK_SECRET_FILE`, `GITHUB_APP_CALLBACK_URL`; `MCP_SECRET_KEY(_FILE)`
   must be set (it encrypts the people's tokens). For the webhook, `TICKETS_WEBHOOK_BASE_URL` and the listener port
   published to the public proxy (`SB_HOOKS_PUBLISH`, docs/deploy/tracker-webhooks.md). code-runner:
   `CODE_ASSIST_URL` (SPEC §88.6).
4. Restart brain-assist. Impostazioni → GitHub shows «Connetti GitHub» to everyone.

Rotating: a new private key or client secret on GitHub, replace the file, restart. People stay connected (their
tokens belong to the App, not to the secret).

### 7.4 Risks

- The people's refresh tokens are as sensitive as PATs: encrypted with `MCP_SECRET_KEY`, revoked on «Disconnetti»,
  and dropped when GitHub says the person revoked the App.
- A space's installation link outlives the person who made it (by design, for the team). Space owners/admins can
  remove it; an uninstall on GitHub removes it everywhere.
