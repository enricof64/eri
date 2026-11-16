## 72. ERI Work, Phase 2 PR 13: the install's GitHub App, opt-in — design and scaffold (2026-10-15, branch `feat/work-p2-github-app`)

[Design](../../design/github-app.md); work-phase2 §6.8. Module `brain-assist/assist/code/github_app.py`; the sync engine's
`resolve_async`. Off unless `GITHUB_APP_ENABLED=1` (routes answer 404); store `github_app.sqlite` next to the history
(`GITHUB_APP_STORE`).

- **Administrators only** (`authz.is_admin`, never a service token):
  - `GET /v1/code/github-app`: `configured`, plus the App's id, slug, URL and owner.
  - `POST …/manifest {redirect_url (https), org?, name?}` → `{post_url, manifest, state}`. The state is the caller's,
    single-use, and lasts 1 h.
  - `POST …/convert {code, state}`: GitHub's one-time code becomes the App's credentials. The key and secrets are
    stored encrypted (`MCP_SECRET_KEY`) and never returned. `409 github_app.exists` if an App is already configured.
  - `GET …/installations` → `[{id, account, repository_selection, connection_id: "app:<id>"}]`.
  - `DELETE …` forgets the local credentials.
- **Manifest**: private; permissions `issues: write`, `metadata: read`, `pull_requests: read`, `contents: read`; events
  `issues`, `issue_comment`, `label`, `pull_request`; webhook `…/hooks/github/app` only when tracker webhooks are on
  (§70). The App-level webhook handler itself is a next step.
- **Tokens**: the App JWT is RS256, with `iat` = now − 60 s, `exp` = now + 9 min, `iss` = the App id. Installation tokens
  are cached in memory until 5 min before expiry and never stored.
- **Tracker sync**: `meta.connection_id: "app:<installation id>"` → `engine.resolve_async` mints an installation token
  (`Credential(kind="app", account="<slug>[bot]")`). The sync `resolve()` refuses such links (`app_connection`). Errors
  pause the tracker with a code (`github_app_disabled`, `github_app_not_configured`, `github_app_rejected`…).
- Tests: `brain-assist/tests/test_github_app.py` covers off by default, admin only, the manifest, the conversion (secrets
  never shown or stored in clear), the state being single-use and personal, the JWT verifying with the App's public key,
  token caching and refresh, installations, and a tracker syncing through the App.

