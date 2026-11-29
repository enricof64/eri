## 734. Write checks: confirm-doc and bridges (audit 2026-11-29) (2026-11-29, branch `sec/s2-authz`)

Two authorization gaps of the security audit of 2026-11-29: a read grant was enough to promote proposals, and a service token could
manage the messaging bridges. Not done on purpose: no change to how tokens are issued.

### 734.1 Contract

- `POST /v1/memory-proposals/confirm-doc` (mem0-api) checks WRITE access on the scope (`act.ensure_write`), like the single
  `/{id}/confirm`. A `reader` grant lists the proposals (GET) but gets 403 here; nothing is promoted.
- `/v1/messaging/bridges*` (brain-assist): the caller must be the installation owner (`authz.is_owner`) and never a service token
  (`authz.is_service`, scope `all`). Link, unlink and login stay owner-only. A reader of the owner's scope is not the owner.

### 734.2 Tests and what is verified

`mem0-api/tests/test_memory_proposals.py::test_confirm_doc_needs_write_access_not_just_read` (control: reader may list, owner confirms);
`brain-assist/tests/test_bridges.py::test_a_service_token_or_a_reader_grant_cannot_manage_bridges` (all seven routes; control: owner 200).
Both fail on the previous code (the service-token case; the confirm-doc case). Not verified: a real deployment.
