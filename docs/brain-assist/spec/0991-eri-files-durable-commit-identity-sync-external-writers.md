## 991. ERI Files: durable commit, RAG identity, post-resync reconcile and external writers (2026-12-20, branch `feat/eri-files-f1b`)

**Implemented (F1b).** ERI Files F1 (spec in `docs/dev/eri-files.md`) writes bytes with a `pending` row, a rename and a
SQL transaction. An independent review (risks 1 to 4) found that the protocol has holes a crash can fall into, that one
`legacy_doc_id` per item cannot describe how the RAG knows a file, that the rule "a local file the server does not have is
uploaded" resurrects deleted files, and that anybody with a shell or SMB can write under the server's feet. This section is
the contract that closes them. The code is in `rust/crates/eri-files-core` (`commit.rs`, `intent.rs`, `identity.rs`,
`sync.rs`, `scan.rs`, `db.rs`) and the tests that break every boundary are in `crash_tests.rs`.

### 991.1 What was weak (read in the F1 code)

| Weakness | Effect |
|---|---|
| `synchronous=NORMAL` | a power cut could lose the `pending` row after the rename: the evidence of the commit vanished |
| `fsync_dir` after the SQL commit, its error ignored | the entry could be lost while the item row said it was there |
| the version directories made by `create_dir_all` were never fsynced | the copy of the old bytes could disappear with its directory |
| recovery re-scanned the folder with `guard: false` and took whatever it found | a file written by somebody else during the crash window was adopted as a revision |
| delete renamed into the trash, THEN wrote the trash row | a crash left the bytes in the trash with no row, and the rescan marked the item deleted with no way to restore it |
| move-replace of a folder: a second rename failing left the target in the trash with no row | same loss |
| the version row stored the index hash for bytes copied from disk | a file changed outside the server had the wrong hash recorded for its saved copy |
| one `legacy_doc_id` per item | the same file seen through six shares has six identities (1,902 recipient-namespace ids in the F0 inventory) |
| the ingest read PROPFIND with a regex keyed on a prefixed name | a server answering with the default namespace produced an EMPTY listing, and an empty listing meant "delete every document" |
| "local file not on the server: upload" after a 410 | the tombstone that said "deleted on purpose" is exactly what expired: the file came back |

### 991.2 The durable commit protocol

Authoritative commits use SQLite in WAL with **`synchronous=FULL`**. Every mutation (`put`, `mkdir`, `delete`, `move`,
`restore`) follows the same order:

1. Stage and preconditions: the bytes are hashed, the base revision, name key, quota and free space are checked, and the
   live file is checked against the index (991.5). The staged file is fsynced.
2. **Intent.** One autocommit statement inserts the `pending` row: operation, paths, the item ids, the **old and new
   hash**, the staged path, the **planned** version slot and trash slot, the actor and the operation id. When it returns
   it is on disk. Nothing in the tree has been touched yet.
3. Version copy (a replaced file) or trash slot: the directories are created one by one with the **parent fsynced**
   after each entry, the copy is written and fsynced, its directory is fsynced.
4. The rename that installs the change (`NOREPLACE` for a new name). A folder replace parks the old target in the trash
   first; every step is in the intent.
5. The parent directories are fsynced. **An error here is an error**, not ignored.
6. **Finalize**, one SQL transaction: item, version or trash row, journal, folder revisions, the operation result and the
   removal of the intent. The same function finalizes a live commit and a recovered one, so they cannot disagree.

**Recovery** runs at start-up, before the listener is bound, and also settles a commit that failed with an ordinary error
(ENOSPC, a failed fsync) in the same call, with the same decision procedure. It never trusts "what is on disk now"; it asks
which state of the protocol it is looking at:

| Observed | Decision |
|---|---|
| the staged file still exists (put) / the source still exists and the destination does not (delete, move) | the rename never happened: **roll back** (remove the staged file and the version copy, drop the intent) |
| the staged file is gone and the live file has the **new hash** / the destination exists and the source does not | **roll forward**: run finalize, including the version row (only if the copy exists) and the operation result |
| anything else (the live file has neither hash, a folder is missing) | **anomaly**: a row in `anomaly` (kind `intent_unresolved`), the bytes untouched, the intent dropped. Nothing is guessed and nothing is adopted |

An anomaly leaves the version copy the intent had written (the old bytes) in `.eri/versions` without a row: it is not
restorable from the API and not pruned, and the anomaly report names the path so a person can look. Linking it back is a
manual step in F1b.

The decision is idempotent: a crash inside recovery leaves the same intent, and the next recovery reaches the same
outcome. Intents written by F1 carry no hashes; they fall back to the old "read the folder" recovery.

A client is acknowledged only after finalize. A commit that fails after the rename (for instance a failed directory fsync)
is rolled forward when the new bytes are in place and the caller still gets the error; a retry is an identical write, which
is a no-op.

**What the tests model.** `crash_tests.rs` injects a **process death** (the call returns at the boundary, no cleanup runs;
the store is dropped, reopened and recovered) at every boundary of `put` (replace and create), `delete`, `move` (plain,
replacing a file, replacing a folder), `mkdir` and `restore`, plus an I/O error (EIO, ENOSPC) at the fsync, copy and
rename steps, plus a crash inside recovery. For each boundary the outcome is asserted exactly (old or new) and then the
invariants: the index agrees with the tree, the old bytes are reachable (live, as a version or in the trash, and restorable),
no stray staging or version file. **They do not model a power cut** (unsynced data lost); that needs a block-level fault
injector. The protocol covers it by ordering (fsync before the step that depends on it) and by `synchronous=FULL`.

### 991.3 Schema migration

`db.rs` keeps the version-1 schema **frozen** (a test pins its hash) and applies numbered steps, each with its version
bump in one transaction. Opening a database written by a newer build is refused. Version 2 adds the intent columns, the
identity table, `op_result` and `anomaly`, and converts the legacy column into identities (the owner is read from the
`/remote.php/dav/files/<owner>/` prefix). The legacy column stays, so the previous binary keeps working after a rollback.

### 991.4 RAG identity

`doc_identity(item, source, owner, href, scope, state)`, unique on **(source, owner, href)**: the same href under another
owner is another identity, and one item may have many. The href is stored exactly as the index holds it. Identities belong
to the item: a **move leaves them alone**, a **rebuild carries them over** with the item. `state` is `indexed` or `stale`.

Removing a document from the index because "the file is not there" is planned by a pure function, `plan_stale`, and
applied (as the `stale` state, never a delete: the RAG writer is stage 6, which stays off in F1b) only when:

* the traversal is **demonstrably complete** (every folder listed, no error, no limit hit, no folder that vanished
  mid-walk); otherwise the plan is **refused**, with the reason;
* the disappearance is not anomalous: more than `max_count` **and** more than `max_ratio` of what is known is refused
  (defaults 50 and 20%; the scanner reads `ERI_FILES_STALE_MAX_COUNT` / `ERI_FILES_STALE_MAX_RATIO`, the Python ingest
  `INGEST_STALE_MAX_COUNT` / `INGEST_STALE_MAX_RATIO`).

The PROPFIND parsers (Python `ingest_core.sources.nextcloud.propfind_entries` and the Rust `golden.rs`) match by
**namespace** (`DAV:`) and not by prefix, count a property only inside a `200` propstat, keep the href byte for byte (it is
the doc_id), and reject an answer that is not a well-formed `DAV:` multistatus instead of reading it as "no files". Both read
the same cases from `shared/ingest-golden/vectors.json` (T2), including the default namespace and answers that are not a
listing.

### 991.5 External writers

A **managed space is writable only through ERI Files.** Anything else (SMB, a shell) is a degraded mode with these rules:

* **Inside the commit path:** before a file is replaced (put over a file, move over a file) its stat is compared with the
  index row (size, mtime, inode). A difference is hashed. A different hash returns **409 `external_change`**, writes
  nothing, leaves the bytes alone and opens an `anomaly` row (`external_change`; `external_missing` if the file vanished).
  A touch with identical bytes is not a change.
* **The periodic scan** runs with `ExternalPolicy::Report` (`ERI_FILES_EXTERNAL_WRITES=report`, the default): a changed
  hash is reported, **not adopted**; created files and deletions are processed as before (and the deletion breaker applies).
  `adopt`, `rebuild` and the CLI scan still adopt, because there the tree is the truth by request.
* A person **accepts** an anomaly explicitly (`POST /v1/files/{space}/anomalies/{id}/accept`, or `scan?accept=1`): only then
  does the new content become a revision. `GET /v1/files/{space}/anomalies` lists the open reports. A report is one row per
  (space, kind, path), refreshed by later scans, never duplicated.
* `verify` (the scrub) only reports; it never rewrites a hash.

Not done here: a separate incoming directory with a completion protocol for the scanners (F2), and recovering the original
bytes of a file truncated before the scanner saw it (reflinking at commit time cannot).

### 991.6 Sync semantics (the server side)

* **Operation ids.** `X-Op-Id` on `PUT /content`, `op_id` in `uploads` and in each entry of `ops`: a UUID chosen by the
  client. The result is written **in the finalize transaction**; a retry with the same id and the same request returns it
  instead of writing again, even if the first attempt crashed after the rename and recovery finalized it. The same id with
  another request is **409 `op_id_reused`**. Results older than 30 days are purged by the daily maintenance.
* **Recursive delete.** In the native API, deleting a non-empty folder needs `base_dir_rev` (the folder revision the caller
  saw): missing is **428 `dir_rev_required`**, stale is 412. WebDAV `DELETE` without a precondition is ordinary client
  behaviour and is unchanged.
* **After a 410 or a lost client database.** `POST /v1/files/{space}/reconcile` takes the client's files (path, BLAKE3,
  `mtime_ns`) and `since_ns` (the last moment the client was known to be in sync) and answers per file: `same`, `conflict`
  (same path, other bytes), `upload` (only when the file is newer than `since_ns` and its bytes are not elsewhere on the
  server) or `quarantine` with a reason: `deleted_on_server` (the bytes are a trashed or replaced item),
  `ambiguous_after_resync` (older than the last sync and absent: the journal that would explain it expired),
  `no_sync_history` (the client has no database), `same_bytes_elsewhere` (identical copies are two files, never merged).
  A quarantined file is reported and never uploaded or deleted by the client's own initiative. Nothing is written.
* **Tombstone expiry** is the existing journal floor: a cursor older than it gets 410; the test compacts the journal and
  purges the trash, then shows that the deleted file is still quarantined, not resurrected.

There is no deterministic multi-client simulator in the repository (the F0 simulator was a spike and was not
imported); the invariants above are tested against the production code instead.

### 991.7 Out of scope here

F2 features, the Apple and Android clients, the migration from Nextcloud and Paperless, the read-only server browser (F4),
and stage 6: **the RAG writer stays off**.
