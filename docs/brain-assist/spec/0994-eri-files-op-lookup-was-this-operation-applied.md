## 994. ERI Files: ask the server whether an operation was applied, and what else a syncing client needs from the server (2026-12-20, branch `feat/eri-files-server-sync-api`)

**Implemented (server half).** The sync client (`docs/dev/eri-files-sync.md`, PR #134) sends every mutation with a
client-chosen operation UUID and the server stores the result, so a retry of the SAME request returns it instead of
writing twice. That covers a lost response while the request is still the one the client wants. It does not cover the case
the simulation keeps finding (about a fifth of the remaining "a deleted file comes back" failures):

1. the client uploads `d`, the server applies it, the response is lost; the client never records the item;
2. the person renames `d` to `a` locally;
3. another writer deletes the item on the server;
4. the client now sees a local file `a` that no server item explains, and uploads it as new: a deleted instance is back.

A replay of the old operation cannot settle it: the fingerprint contains the path, so replaying with the renamed file would
create `a`'s bytes at the old name if the operation had NOT been applied. The client needs a call that only reads.

### The endpoint

`GET /v1/files/{space}/ops/{op_id}` (a device token that can read the space; `op_id` a UUID, any case):

* `200 {"op_id": "...", "kind": "put|mkdir|move|delete", "item": "<uuid of the item>", "content_rev": n, "place_rev": n,
  "hash": "<blake3 hex or null>", "deleted": false, "ts": 1766000000}` when the operation was applied. `deleted` is true when
  the item has been deleted since (trash, purged, or replaced by a move); `hash` is the content the operation left on the
  item (`null` for a folder, and for results stored before this field existed).
* `404 {"error":{"code":"unknown_op","op_result_floor":T,"retention_days":30,"epoch":E}}` and the header `X-Op-Floor: T`
  when there is no record. See **Retention**.
* No side effect, no new table: it reads `op_result` (`space`, `op_id`, `kind`, `item`, `result`, `ts`), which the commit
  path already writes in the same transaction as the journal row. It is per space: an id applied in another space is unknown.
  Only the operations that carry an `op_id` are recorded (`PUT /content` with `X-Op-Id`, `op_id` of an upload, of each entry
  of `ops`).

### Retention

Operation results are kept **30 days** (`OP_RESULT_DAYS`; the nightly maintenance runs `purge_op_results`). The floor is
server-provided and durable: every purge writes `meta.op_result_floor` (the purge cutoff, unix seconds, only ever moving
forward) in the same transaction that deletes the rows, and a **rebuild** of the index (which carries no results) raises it
to the rebuild time. The meaning of a 404:

* the operation was sent **after** `op_result_floor`: no record means it was **not applied**. Upload as new;
* the operation was sent **at or before** the floor: the record may have existed and been forgotten. The answer is
  **unknown**, never "not applied". The client treats the upload as unsettled and falls back to its quarantine rule.

**The epoch is the rule, the clock is a hint.** A rebuild of the index drops every result and raises the epoch; a floor
stamped with the server's clock cannot be compared safely with a client clock that may be minutes off. So: **a 404 whose
`epoch` differs from the epoch the client sent the operation under is always unknown** (`op_expired` when the client passes
`?epoch=<n>`), whatever the times say. Within one epoch the client compares its own persisted send time with
`op_result_floor` (or `X-Op-Floor`), and may pass `?sent=<unix seconds>`: then a 404 is `op_expired` when `sent <= floor` and
`unknown_op` otherwise. A client should send both parameters, and should treat a send time within a few minutes of the floor
as unknown (its clock may be off).

### The expected-item precondition (`ops`)

An entry of `POST /v1/files/{space}/ops` that addresses an item by **path** (`move` by `from`, `delete` by `path`) may carry
`"expected_item": "<item uuid>"`. If the item at the path is another one (the name was deleted and recreated, or taken by
another writer), the entry is refused with **409 `item_mismatch`** and the item that is there in `error.current`; nothing is
touched. It is checked inside the commit, after the replay of a stored result and before the revision check, so it cannot
race with another writer, and a retry of an applied operation still returns its stored result whatever stands at the path
now. A path that does not exist is still 404; a malformed id is 400. `mkdir` has no item to expect. WebDAV is unchanged.

### The journal sequence never goes back

`compact_journal` forgets rows and raises `space.journal_floor`. The next `seq` used to be `MAX(seq)+1` over the surviving
rows, so a journal emptied by compaction restarted at 1, below every client's cursor and below the floor: every client got
`410` for ever. The floor is the persisted high-water mark: `next_seq = max(MAX(seq), journal_floor) + 1`, and the `head` of
`/changes` is never below the floor either. The `410` body now names where to resume: `{"error":{"code":"resync",...},
"epoch":E,"head":H,"cursor":"E.H"}`; the client reads it BEFORE listing the tree, lists, then continues from that cursor.

### Trash slots

A delete parks the item at `.eri/trash/<space>/<second>[-n]/<path>`. A file `x` trashed and then `x/y` (the name recreated as
a folder) in the same second chose the slot in which `x` is a file and failed with ENOTDIR. A slot is now free only if the
target is absent and no component of it inside the slot is a file.

### Known gap: the journal does not name ancestors

A journal row names the item that changed, its parent and (for a move) the new place. Folder revisions (`dir_rev`) are
stamped on the parent chain in the same transaction (`touch_dirs`), but **no row names the ancestors**, so a client reading
`/changes` cannot observe that a folder's `dir_rev` moved unless it derives it: every ancestor of `parent` (and, on a move,
of the old parent, which the row does not carry) took `dir_rev = seq` of that row. A client that wants `base_dir_rev` for a
recursive delete must therefore either re-read the folder (`GET .../items/{uid}`, `dir_rev`) or recompute it from the rows
and its own tree, and it cannot recompute the old-parent side of a move. Not fixed here: naming ancestors, or carrying
`old_parent`, changes the volume and meaning of the journal. Proposed for a later step: `old_parent` on `move` rows.

### Acceptance

* the server tests (`rust/bins/eri-files-server/tests/sync_api.rs`, `eri-files-core` `commit::tests`): apply a put with an op
  id, delete the item, `GET` the op: `200`, `deleted: true`; an unknown id: `404`; an id the retention forgot: `404` with the
  floor, `op_expired` for an operation sent before it or under another epoch; `expected_item` refused with 409 and accepted when right; a journal
  emptied by compaction keeps counting and the 410 names the resume cursor; a file then a folder of the same name trash in
  a row;
* the simulation (`ERI_SIM_STRICT=1`, 1,000,000 seeds) has no I7 failure whose trace has an applied upload with a lost
  response; the seeds listed in `tests/blocked_on_server_op_lookup.txt` are removed from the skip list (client side, #134).

### Not proposed

A tombstone table keyed by instance id (item ids are reused by a rebuild; bytes are what the client can compare), and any
change to the fingerprint of the existing operations.
