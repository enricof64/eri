## 848. Connector plugins and Google Drive, read only (2026-12-06, branch `feat/projects-connectors`)

Design: `docs/design/2026-12-05-business-projects.md` sections 4 and 10. A library change (`packages/brain_core/connectors/`):
no endpoint, no tool and no UI yet, so no client contract moves; this section fixes the interface the next changes build on.

### 848.1 Contract

- `plugin.py`: a provider implements any subset of `auth`, `sync`, `stats`, `publish` (typed `Protocol`s), declares an `Info`
  (key, capabilities, **the permission level of each capability**, cost model, the host allow-list, the guide
  `docs/connectors/<provider>.md`, the manual fallback). Levels: `read` < `draft` < `write_approved` < `write_auto`.
  `write_auto` is the owner's own `trusted` mark (AGENTS.md hard rule 6) and is **not implemented**: `effective_level`
  never returns it and `guard_write` refuses everything but `write_approved`. `publish.send` takes only an `ApprovedDraft`
  whose digest binds channel, account, text and time, so an edit after approval invalidates it.
- `conformance.check(plugin)` runs at `Registry.register` and in each plugin's test: required methods per capability, a declared
  level per capability (a `publish` needs at least `write_approved`), no `write_auto`, a non-empty allow-list of plain provider
  hosts, a guide, a manual fallback, no method of an undeclared capability, no credential-like attribute (**no OAuth client id or
  secret is ever shipped**).
- `gdrive.py`: `DriveReadClient` (GET only, one request path, the Drive API host only, no redirect followed, a callable that
  returns a short-lived access token) and `DrivePlugin` (`sync` at level `read`: folder tree, Docs/Slides/Sheets exported as
  text, plain text files, `changes` cursor, `in_tree` parent walk). `create_file`/`update_file` only call the write guard and
  stop: Drive writes wait for the approval card. Guide: `docs/connectors/google-drive.md`.

### 848.2 Not done, on purpose

Wiring the plugin into the ingest cycle and the Google Connect consent (a `drive_read` feature), the project folder picker, the
catalogue card, Drive writes, and the other providers.

### 848.3 Tests

`packages/brain_core/connectors/test_plugin.py`, offline with `httpx.MockTransport`: levels and the write guard, the digest,
conformance failures one by one, Drive list/fetch/changes/in_tree, typed errors without the response body, redirects and foreign
hosts refused, writes refused below `write_approved` and at `write_auto`, an AST check that the client has no write verb.
