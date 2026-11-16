## 64. ERI Work, Phase 2: sweep of orphaned ticket attachment files (2026-10-15, branch `feat/work-p2-files-sweep`)

Closes the gap of §61.2: deleting a ticket in mem0-api removed its attachment rows but left the files on brain-assist's
disk. Modules: brain-assist `tickets/files_sweep.py` (new), `main.py`; mem0-api `tickets.py`.

- **mem0-api** `POST /v1/internal/tickets/attachments/known {ids}` (service credential only, ≤ 1000 ids, `404
  spaces.disabled` with the flag off): `{known: [...]}`, the ids that still have metadata. Ids only, other strings ignored.
  A store failure answers `503`, never «none known».
- **brain-assist** worker `ticket_files_sweep`, every `TICKET_FILES_SWEEP_S` (6 h, first pass 10 min after start;
  `TICKET_FILES_SWEEP=0` or spaces off = no worker):
  - considers only `ta_<ulid>` / `ta_<ulid>.part` files inside `ws_<ulid>` folders of `TICKET_FILES_DIR`, older than
    `TICKET_FILES_GRACE_S` (1 h: an upload writes the file before registering it); symlinks are never followed;
  - removes a file only when mem0-api **answered** and did not list its id; any error removes nothing;
  - removes the `.part` left next to a registered file, and space folders left empty.
- Tests: brain-assist `test_files_sweep.py` (unknown old files removed, registered / young / foreign names kept, nothing on
  404/403/500, symlinks, switches); mem0-api `docs_harness.scenario_attachments` (the route, service only, before and
  after a delete; also on real Postgres through `pg_tickets_check.py`).

