## 862. Google Drive, read only: consent, folders, sync and ERI tools (2026-12-10, branch `feat/google-drive-connect`)

Builds on SPEC §848 (connector plugins and the Drive client) and §824 (the incremental Google feature `gmail_readonly`): Drive is one more
feature of the SAME Google account, with the same rules. ERI reads Drive; nothing in this section writes to it.

### 862.1 Contract

- **Feature `drive_readonly`** (`mem0api/google_api.py`): one scope, `https://www.googleapis.com/auth/drive.readonly` (a *restricted* scope). Asked
  by incremental authorization on an account already linked (`POST /v1/users/<me>/google/connect {account_id, features:["drive_readonly"]}`): Google
  shows only the new permission. Required, not optional: if the person unticks it, `409 google.drive_not_granted` says exactly that and the account
  stays as it was (a brand-new account whose grant is refused is revoked, like Gmail). Never `drive` (full) and never `drive.file`.
  Account view (`GET /v1/users/<me>/google`): `drive: {enabled, granted, allowed}` and `drive_folders: [...]`.
  `DELETE /v1/users/<me>/google/accounts/<id>/drive` = «Stop Drive access»: the feature goes off, the linked folders are forgotten, the next ingest
  cycle removes what they had indexed; Google keeps the permission until the person removes ERI (the reply says so).
- **Folders** (`mem0api/google_drive.py`, table `brain_google_drive_folders`, migration `0030_google_drive`): on the person's OWN session and OWN
  account only (a second person gets 403/404).
  `GET …/accounts/<id>/drive/folders?parent=root|<id>` is the picker (sub-folders only, never put into a query unless it matches the id alphabet);
  `POST …/drive/folders {folder, project?}` links a folder (a bare id, or a drive.google.com/docs.google.com `https` link: `/folders/<id>` or `?id=`),
  after Google confirms it exists, is a folder and is readable; `project` is a short slug kept as a label; at most 20 folders per person;
  `DELETE …/drive/folders/<id>` unlinks; `GET …/drive` shows the status (`state` never|ok|error|needs_reauth, `error` a stable code, `files`, `indexed`, `last_sync`).
- **Internal routes** (service token): `GET /v1/internal/google/drive/accounts` (id and address, no token), `POST /v1/internal/google/drive/<user>/<account>/token`
  (an access token of about an hour, requested with the single scope `drive.readonly`; 403 not enabled, 409 `google.needs_reauth`, 429 + Retry-After),
  `GET /v1/internal/google/drive/folders` (the ingest's work list: folders and accounts, each with `active`; **503** when Google is not configured,
  never an empty list), `POST …/<user>/<account>/folders/<folder>/status` (what one cycle did).
- **Sync** (`mem0-ingest/ingest_core/sources/gdrive.py`, one more job of the ingest cycle, every 6 hours): through the connector plugin of §848
  (`DrivePlugin.list/fetch`; doc id `gdrive:<account>/<fileId>`, stable across renames and moves). Google Docs and Slides become text, Sheets the first
  sheet as CSV, text files are read, PDF and DOCX go through the usual extractors (20 MB cap); other binaries are not downloaded. Indexed in the RAG
  under the PERSON (source `gdrive`, `meta.correspondent = "Google Drive · <folder name>"`, `meta.document_type = "project:<slug>"` when linked).
  Idempotent and bounded: an unchanged file (same Drive version) is not read again; at most 150 files per folder per cycle (the rest waits); the
  connector caps a listing at 2000 files and 20 levels. **Removal** (a file trashed or moved out of the linked tree, a folder unlinked, Drive stopped,
  account disconnected) happens only when that account's listing succeeded in full or the account is no longer in the work list at all; a grant that needs
  reconnecting (`active: false`) or a listing that failed keeps everything («cannot read» is never «empty»). No weekly distillation and no Markdown
  mirror for Drive files.
- **ERI tools** (`brain-assist/assist/drive_api.py`, `tools/drive.py`; pack `filing`, tail of the tool list, `PRIVATE_READ_TOOLS`, eval `READ_ONLY`):
  `drive_search(query, kind?, limit?, account?)` (name or content contains the words, never the trash, up to 40) and `drive_read(file_id, offset?, account?)`
  (text of Docs/Slides/Sheets and text files, 3,500 characters per call; for a PDF, an image or an Office file only the details and the link). The caller's own
  Drive only: the account is taken from the caller's identity, an `account` argument can only pick among THEIR accounts, and only in a private conversation of a
  person profile (`files.allowed`). Offered only to people who have Drive on. Names and text come back inside an untrusted block. The client can issue only GETs
  to `/files`, `/files/<id>` and `/files/<id>/export` and never follows a redirect; a test fails if a write verb or a write scope appears.
- **Web dashboard**: Settings → Connections → Google: each linked account has a «Google Drive» block (allow, link a folder by link or with the picker, project, status, unlink, stop).
  Search in Settings finds it with «drive».

### 862.2 Not done, on purpose

- Project-scoped retrieval of Drive files: the link is a label on the indexed documents (`document_type project:<slug>`), not yet a filter in `project_files`.
- The `changes` feed: the plugin has it (§848) but each cycle lists the folders in full and skips unchanged versions; fine at 2,000 files per folder.
- Copying a Drive file to Nextcloud, Drive writes, shared-drive specifics beyond `supportsAllDrives`, a «sync now» button (the cycle runs every 6 hours).
- Native Android/iOS UI: the apps do not render the dashboard's connections card; they use the web settings. Not built here.

### 862.3 Tests and what is verified

`mem0-api/tests/test_google_drive.py` (fake Google: scope, incremental and granular consent, link by id/URL/hostile strings, picker, second person refused, stop, internal routes,
503 on unconfigured Google, reauth, status report, GET-only AST); `mem0-ingest/test_ingest_gdrive.py` (indexing under the person with project meta, unchanged files not re-read,
trashed and moved-out files removed, nothing removed on a failed listing / unavailable work list / reauth, unlink and stop remove, other people untouched, per-cycle cap);
`brain-assist/tests/test_drive.py` (wrapped output, injection-proof query, paging, binaries metadata only, own account only, shared and channel profiles refused, plain errors, GET-only client);
`packages/brain_core/db/test_google_drive_migration.py`; `mem0-dashboard/tests/google-drive.test.mjs`.
**Not verified:** a run against a real Google account (consent screen, the picker, a real folder, quota), the Drive API enabled in the real project, the ingest cycle against the real RAG, and the dashboard in a browser.
