## 61. ERI Work, Phase 2 PR 3: project hub API, decisions and documents, attachments (2026-10-15, branch `feat/work-p2-hub`)

[Design](../../design/work-phase2.md) §2 (attachments), §9 (project hub), §12 PR 3. Migration `0008_project_docs`
(+ rollback). Modules: mem0-api `project_docs.py` (new), `tickets.py`, `projects.py`; brain-assist `work_hub.py`
(new), `tickets/client.py`.

### 61.1 Decisions and documents (mem0-api)

A project document is a **decision** (ADR-style, `proposed · accepted · superseded · rejected`, key `ADR-<n>`)
or a **doc** (`draft · published`, key `DOC-<n>`); numbered per project and kind, markdown body ≤ 256 KiB,
optimistic version. Work spaces only, `SPACES_ENABLED` on; the space is the project's (no copy).

| Route | Capability |
|---|---|
| `GET /v1/spaces/{sid}/projects/{pid}/docs?kind=&status=&q=&limit=` | `projects.read` — list without bodies (`excerpt`), newest activity first, `can_write` |
| `POST …/docs` `{kind, title, body?, status?, supersedes?}` | `projects.write` (a project-scoped member with role `member`, not `guest_readonly`) |
| `GET …/docs/{id}` | `projects.read`; `can_write`, `can_delete` |
| `PATCH …/docs/{id}` | `projects.write`; version required (`428 docs.version_required`, `409 docs.conflict` with `current`) |
| `DELETE …/docs/{id}` | the author with `projects.write`, or `links.write` (owner/admin) |
| `GET …/projects/{pid}/memories?limit=` | `memory.read` in that project — the space's memories tagged with the project's slug |

- **Supersession**: a decision saved `accepted` with `supersedes` = another decision of the project marks that
  one `superseded` in the same transaction.
- **A project with documents is not deleted** (`409 project.has_docs`), like `project.has_tickets`.
- Audit rows `doc.create`, `doc.update`, `doc.delete` (ids and field names only).
- Errors: `docs.work_only`, `docs.not_found`, `docs.bad_kind|bad_title|bad_body|bad_status|bad_supersedes`.

### 61.2 Attachments

- **Bytes in brain-assist**, under `TICKET_FILES_DIR` (default `ticket-files/` next to the chat history), one file
  per attachment `<space>/<ta_ulid>`. **Metadata in mem0-api** (`brain_ticket_attachments`: name, sniffed type, size,
  sha256, uploader, optional own comment), returned with the ticket (`attachments`).
- brain-assist routes, in the work space the URL names (else `404 space.not_found`):
  - `POST /v1/app/spaces/{sid}/tickets/{ref}/attachments` (multipart `file`, optional `comment_id`): ≤
    `TICKET_FILE_MAX_BYTES` (20 MB, `413 tickets.file_too_large`), type read from the bytes, registered in mem0-api
    **as the person** (`tickets.write`, or `comments.write` on their own comment; at most 50 per ticket); a refusal
    leaves no file.
  - `GET /v1/app/spaces/{sid}/attachments/{aid}`: served only after mem0-api confirms the ticket is readable, always
    `application/octet-stream` as a download (`Content-Disposition: attachment`, `nosniff`, `no-store`); the real
    type in `X-Attachment-Type`. (§84: `?inline=1` shows a raster image in place; no symlink is followed.)
  - `DELETE …/attachments/{aid}`: the uploader with `tickets.write`, or `tickets.delete` (owner/admin); the file is
    removed after mem0-api.
- mem0-api registers and removes attachments **only through the internal door** (`/v1/internal/…`, service
  credential acting as the person); people read metadata with the ticket and `GET /v1/spaces/{sid}/attachments/{aid}`.
  Events `attach` / `detach` carry the id and size, never the file name.
- Deleting a ticket in mem0-api removes its metadata; the bytes stay until a later sweep (none ships here).

### 61.3 The project hub (brain-assist)

`GET /v1/app/spaces/{sid}/projects/{pid}/hub` — one call for the project page, in that work space only; an
unknown or unreadable project is `404 project.not_found`. Sections, built in parallel, each failing alone
(`errors: {section: code}`, `partial: true`, 8 s per section):

`project` (with links) · `tickets` (open by category, assigned to the caller, most recent) · `decisions` ·
`docs` · `memory` · `activity` (the project's latest ticket events, `feed?project=&latest=`) · `chats` (the
project's chat folder as the caller sees it) · `code` (ERI Code sessions of the project, only with a codebase and
the caller's code permission there).

Everything from mem0-api is asked **as the person** (internal routes with `as_user`). The ticket feed gains
`project` and `latest=N` (§59.2).

### 61.4 Also fixed

`assist/tickets/client.TicketError` overwrote `HTTPException.detail` with mem0-api's message, so a ticket error
reaching an app lost its code (`http.403` instead of e.g. `space.forbidden`).

### 61.5 Tests

- mem0-api `tests/docs_harness.py` + `test_project_docs_api.py` (in-memory) and `pg_tickets_check.py` (real
  Postgres, `scripts/db-migration-rehearsal.sh 0008_project_docs`: apply, no-op re-apply, scenarios, previous
  images' queries, rollback identical, apply again): numbering, statuses, supersession, versions, rights, a
  project-scoped member (member / read-only / not invited), isolation (another project, another space, a
  non-member, a bound token, a personal space), the delete guard; attachments only through the internal door,
  read with the ticket, deleted by the uploader, never through another space, no file name in the events; the
  project's memories; the latest activity; flag off; the schema mirror.
- brain-assist `tests/test_work_hub.py`: the hub only inside its space; sections as the person; a failing section
  does not blank the page; chats from the folder; upload / download / delete, type sniffed, refused upload leaves
  no file, download only with mem0-api's yes, path traversal, size limit.

### 61.6 Project documents in the personal space (2026-12-03, branch `fence-docs-personal`)

Part of removing the work/personal fence, same shape as SPEC §58.7: the project documents routes no longer answer `422 docs.work_only`
for a personal space. Its owner uses them; everybody else (the server administrator included) gets `404 space.not_found`, and a
document is found only through the space of its project. No migration. `sync.work_only` (tracker sync) is left as it is for now.

