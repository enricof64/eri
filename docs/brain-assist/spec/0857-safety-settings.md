## 857. Safety settings: what Classic does without asking, per person, in Settings (2026-12-10, branch `feat/safety-settings`)

§855 relaxed Classic and §856 gave its parameters one definition shared by ERI Chat, ERI Code and QuERI. This section makes them **the person's own choices**: stored server side, edited in Settings (web first, apps after), validated, audited and never below a shipped minimum.

### 857.1 API

`GET /v1/app/settings/safety` → `{settings, stored, defaults, choices, limits, locked, audit}` (the shape of §182's app settings). `settings` are the effective values: the defaults with what the person stored on top; a stored value that is no longer valid is ignored whole.
`PUT` accepts any subset (null = unchanged); an unknown field, a non-public host, a command outside the catalogue or too many hosts is a **422 whose code names the field** (`safety.known_hosts_extra`, `safety.own_toolchain`…).
Personal space only (403 `safety.personal_only`). **A change needs the person's own client**: `strong_caller.names_ok`, i.e. the browser signed in with the identity provider or the person's app (403 `safety.not_allowed` for a LAN identity, an unrestricted token, an agent's token or a CLI machine token). Reading is open to any of the person's tokens: QuERI reads it at start.
The fields, bounds, catalogue and the lists are those of §856.2; brain-assist keeps a copy of the validation (the images are separate) and `tests/test_safety_settings_parity.py` fails when it differs from `classic_params.py` (same fields, defaults, catalogue, lists and the same verdict on a table of inputs).

### 857.2 What is editable, what is not

Editable: `relaxed` (off = the old Classic), `known_hosts_extra` (public host names for plain GETs), `own_toolchain` (switch whole groups of the session's own commands; never a typed command), `default_autonomy` (the level of a **new** session or crew), `human_gate_default` (§854.11).
**Read only, explained** (`locked`): what arms the exfiltration guard and what does not (§855.2), and the **hard denies** no value can lower: the deny list, the secret scan, protected paths, the remote-machine rules, the privacy guard. Nothing in the editable fields reaches them: a value can only widen the plain-GET list with public names, narrow or restore the catalogue, or switch the relaxation off.
`default_autonomy` is a **default**, never a consent: a new ERI Code session takes it only when the request names no level (an automatic default only with the request's own `auto_confirmed`); a new crew takes it when the body has no `autonomy`, and an automatic crew is still confirmed once and started only from the person's own client (§854.2, §854.4).

### 857.3 Where the values are used

New ERI Code sessions carry them (`meta.classic_params`, validated again by the runner, §856.4); a session keeps the values it started with. QuERI reads them from this route at start. The crew runner reads `human_gate_default` for the owner (§854.11). The audit is **content-free**: `{at, by: web|app, fields: [names]}` (last 50, and a log line with the names only); the host names and every value stay out of it.

### 857.4 Web

Settings → Chat → «Sicurezza di ERI Code» (old id `sicurezza`, page `me-chat`, card `safety`): one switch, the host list, the groups of commands, the defaults, the two read-only lists with their reasons, the recent changes. Strings in English and Italian (`tab.sistema.safety.*`, `settings2.card.safety.*`); the section is reachable from Settings deep links and answered by the Settings smoke (tolerant of an empty answer). Own nginx entry: `app/settings/safety`.
Not built: the apps' screens (next PR, only once this one is green), and a QuERI command to edit them (they are edited here).

### 857.5 Tests

`tests/test_safety_settings.py` (defaults and the read-only lists, per-person storage, every bound, the strong client, the content-free audit, a hand-edited bad file ignored, a new crew at the default, the gate default), `tests/test_safety_settings_parity.py` (22 cases against the runner), `mem0-dashboard/tests/safety-settings.test.mjs` (model, hosts, patches, routes, nginx, both languages), the Settings route/page/allowlist/i18n tests, the Settings smoke.

### 857.6 ERI Chat (Android and iOS, shared Kotlin)

The drawer tile «Sicurezza» opens the same settings (`SafetyScreen`, shared `commonMain`): one field per request through `PUT /v1/app/settings/safety`, the server's view taken back after each change, a refusal (for example `safety.not_allowed`) shown as a notice. Hosts are checked on the phone with the server's rule before sending. The read-only protections are listed, not editable. Tests: `SafetyTest` (model), `SafetyApiTest`, `SafetyViewModelTest`.
