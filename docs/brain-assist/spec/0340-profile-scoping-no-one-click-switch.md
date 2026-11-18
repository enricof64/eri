## 340. Profile scoping: no one-click switch to another person (2026-11-18, branch `feat/admin-enter-as`)

Owner report: Settings showed «Stai configurando come: Chiara» while signed in as the owner, and the
dashboard offered `enrico | chiara | family | jarvis` chips that switch the data scope in one click.

### 340.1 Contract

- Root cause of the preselected person: three independent paths. (1) «Gestisci utenti» preselected the first
  person other than self and loaded her connector forms at once, which wrote a `view` row in `brain_admin_audit`
  (`services.py` `_audit_view`) and told her. (2) «Collegamenti» followed the header chip (`state.user`, kept in
  `sb-user`) for administrators. (3) the admin service editor defaulted to `state.user`.
- Now every Settings panel opens on the signed-in person and loads only her own data. Another person's
  configuration is opened only by the explicit «Configure as <person>» (confirmation first; a second one for another
  administrator). Nothing is audited on opening Settings; the server still audits every explicit read/edit.
- The header chips no longer list other people or agents. A shared scope (`kind: shared`, e.g. `family`) is
  offered only in Memories, Documents and Search, labelled «Family (shared)»; leaving those sections returns to the
  person. A remembered `sb-user` that is another person or an agent is discarded at load.
- The server API is unchanged (`user_id` query parameters keep working and keep the per-person authorisation).
- Not done here: the real «Configure as» session (SPEC 321).

### 340.2 Tests and what is verified

`mem0-dashboard/tests/gestisci.test.mjs` (default target, enterable people, chips, stored-profile reset, source
guards); shell tests; i18n-lint and ui-lint clean.

### 320.3 «Configure as» in the dashboard (client of SPEC 321)

- Gestisci utenti: «Configura come <persona>» lists the hard limits in plain language, asks for confirmation (a
  second wording for another administrator), calls `POST /v1/impersonation/start`, checks `status` (a dropped
  Secure cookie is reported), then reloads the dashboard as that person. The household stays a separate
  «(spazio condiviso)» entry opened as shared configuration.
- A persistent top banner (`role="region"`, labelled, a real button reachable by keyboard) on the dashboard and on
  the chat page, driven only by `GET /v1/impersonation/status`: «Sei <nome>: … Clicca qui per uscire». Exit ends the
  session on the server and lands on Gestisci utenti. The dock and the chat are not offered meanwhile (nginx
  closes the assistant: it would answer as the administrator).
- `api.js`: `impersonation.expired` reloads as the administrator; refusals show the localized «sit with her» text.
- The admin service editor lists the signed-in person and the assistant agents (no other people); another person's modules are reached only through
  the session. The server's direct admin API (`self_or_admin`) still exists for scripts: audited, mail owner-only.
- The audit list knows the four new actions (it/en).
