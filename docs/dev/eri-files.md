# ERI Files (F1: the archive, server side)

ERI Files keeps files as **plain files in plain folders** and puts on top of them an index (SQLite, rebuildable), a
journal for sync clients, a WebDAV bridge and a document pipeline (read, classify, deadlines, review). The tree on disk
is the truth for bytes: if the server disappears, the folders are there, with the original names, and so are the
versions and the trash (`.eri/`, also plain files).

This page is the contract of **F1** (`rust/crates/eri-files-core`, `rust/bins/eri-files-server`, binary `eri-files`).
F1 runs **next to** the file server and the document manager in use today: it does not touch their data, it does
not migrate anything, and it does not write `source=files` into the RAG index (stage 6 is off). The cutover is a
later phase (F3).

## On disk

```
<volume>/
  spaces/<space>/...      the tree, exactly as the people see it (or an explicit directory: `adopt`, `space-add --dir`)
  .eri/
    meta.sqlite           the index and the journal (WAL). Rebuildable: `eri-files rebuild`
    tmp/                  uploads in progress (same filesystem as the tree: a commit is an atomic rename)
    versions/<space>/<path>/<UTC stamp>--r<rev>.<ext>     the content a write replaced (a reflink, else a copy)
    trash/<space>/<UTC stamp>/<path>                       what was deleted (30 days)
    text/<blake3>.txt     extracted text by content hash (never a blob in the index)
    backup/               the daily snapshot: meta-YYYYMMDD.sqlite (VACUUM INTO) and docs-YYYYMMDD.jsonl
```

- A **volume** is a direct disk path on **one** filesystem. Never `/mnt/user` (FUSE): there `RENAME_NOREPLACE` and
  reflinks fail, and the server **refuses to start** on a volume that cannot do the no-replace rename.
- By default the files live on the volume of the archive (an HDD is fine); a space can sit on another volume
  (`space-add --volume`, or later `space-move`) or at an explicit directory on the same filesystem (`--dir`).
- Versions are reflinks where the filesystem has them (independent inode: an in-place write by a shell or `rsync
  --inplace` never alters a version) and full copies otherwise. Restoring a trashed or versioned file needs the same
  space on the volume as the file itself.

## The commit path

Every writer (the WebDAV bridge, the native API, the scanner, the recovery) goes through the same `Store::commit_*`:
stage in `.eri/tmp` (fsynced) -> checks (parent, name key, base revision, quota, free space, the live file still matches
the index) -> **a durable intent** (`pending`: paths, old and new hash, version and trash slots; SQLite WAL,
`synchronous=FULL`) -> version of what is replaced (copy and directories fsynced) -> atomic rename -> directories fsynced
(errors propagate) -> one SQL transaction (item, version, journal, folder revisions, operation result, intent removed).
A crash in between leaves the intent; **before the server listens**, recovery decides from the staged file and the hash
of the live one: roll back, roll forward, or report an `anomaly` and touch nothing. The contract, with the tables of
weaknesses and decisions, is SPEC 991; the tests that break every boundary are `crash_tests.rs`
(`cargo test -p eri-files-core crash_tests`). They model a process death, not a power cut.

- **Operation ids.** `X-Op-Id` (PUT `/content`) or `op_id` (uploads, each entry of `ops`): a retry returns the stored
  result; the same id with another request is 409 `op_id_reused`.
- **Resumable uploads keep a time.** `POST /v1/files/{space}/uploads` takes `path`, `size`, optional `hash` (BLAKE3, hex),
  `op_id`, `create_only` or `base_content_rev`, and optional `mtime_ns` (nanoseconds since the epoch, 0 to one day ahead,
  else 400): the committed file keeps that modification time. The import tool (`eri-files-migrate`,
  [operate/files-migration.md](../operate/files-migration.md)) uses it so a copied tree keeps the dates of the source.
  The parent folder must exist (409 `parent_missing`).
- **Was it applied?** `GET /v1/files/{space}/ops/{op_id}` reads the stored result (`item`, `content_rev`, `place_rev`,
  `hash`, `deleted`) or answers 404 `unknown_op` with the retention floor (`op_result_floor`, `X-Op-Floor`; results are kept
  30 days, `?sent=<ts>` turns an older-than-retention 404 into `op_expired`). Entries of `ops` that address a path accept
  `expected_item` (409 `item_mismatch` when another item is there). SPEC 994.
- **Many items at once.** `POST /v1/files/{space}/lookup` `{"ids": [...]}` (1 to 500) answers `items` (the listing JSON, in the order
  asked) and `missing` (unknown, elsewhere, deleted or not visible to the caller, with no distinction). A client that read the journal
  describes the changed items with it instead of one `GET .../items/{uid}` each.
- **Polling.** `GET /v1/files/spaces?heads=1` answers only `name`, `kind`, `scope`, role flags, `epoch`, `head`, `root`, `shared_roots`:
  the usage sums (`used_bytes`, `versions_bytes`, `quota_bytes`, a `SUM` over the whole space) are left out. An older server ignores the
  parameter. Measured on 100 000 items: 7.6 ms full, 0.25 ms with `heads=1` (median of 20).
- **Journal.** `seq` never goes back (the floor is the high-water mark after a compaction); a 410 body carries `head` and
  `cursor` to resume from after listing. The journal does not name ancestors: SPEC 994, "Known gap".
- **Recursive delete** in the native API needs `base_dir_rev`: 428 `dir_rev_required` otherwise.
- **Recursive delete "as of" what the caller saw.** A `delete` entry of `POST /v1/files/{space}/ops` may carry `as_of`: the `cursor` of
  `GET .../changes` the caller had applied (`<epoch>.<seq>`; the sealed cursor for a person who sees only some folders). The server then
  refuses the delete, inside the same write lock that performs it, when any live item below the folder has a journal row after that
  position (added, edited, moved in, restored): the entry answers `status` 409, `error.code` `changed_since`, `error.changed_count` (how
  many) and `error.changed` (the first 20 item ids, never names or paths), and nothing is deleted. With nothing changed the delete goes
  ahead even though the folder is not empty (no `base_dir_rev` needed); when `base_dir_rev` is sent as well, both must hold (412
  `stale_revision` otherwise). A position of another epoch or older than the journal horizon, or a sealed cursor that is not the
  caller's, is 410 `resync` (list the folder again); a malformed one is 400 `bad_request`. Retried with the same `op_id` after success it
  answers the stored result; a refused attempt stores nothing. Without `as_of` nothing changes (428 `dir_rev_required` for a non-empty
  folder without `base_dir_rev`). Clients (`eri-sync`, the Finder) are connected to it separately.
- **External writers.** A managed space is writable only through ERI Files. A commit over a file that changed outside is
  409 `external_change` and nothing is written; the periodic scan **reports** a changed hash (`GET /v1/files/{space}/anomalies`)
  instead of adopting it (`ERI_FILES_EXTERNAL_WRITES=report`, default; `accept` restores the old behaviour); a person accepts
  with `POST .../anomalies/{id}/accept` or `scan?accept=1`.
- **After a 410 or a lost client database** the client posts its files to `POST /v1/files/{space}/reconcile`: `same`,
  `conflict`, `upload` (provably new) or `quarantine` (never auto-uploaded). The evidence that bytes were deleted on purpose
  (deleted rows, replaced versions, table `deleted_evidence`, schema v5) is carried across `maint::rebuild`, also a second one.
- **Identities.** `doc_identity` (item, source, owner, exact href, scope, state) replaces `legacy_doc_id` as the model: one
  item, many identities, kept across moves and rebuilds. The stale planner refuses an incomplete traversal or a mass
  disappearance.

- **ETag = revision.** Files: `<content_rev>-<hash16>`; folders: `d<dir_rev>` (the last journal `seq` that touched the
  subtree). An identical write is a no-op: the revision does not move. `If-Match`/`If-None-Match: *` mean what they say.
- **Names** are unique per folder by `casefold(NFC(name))` and are never rewritten. `A.txt` over `a.txt` is a 409.
- **The write side stays inside the tree.** Reads open every directory with `O_NOFOLLOW`; so do the writes now: `mkdir`, the rename of a commit, a move, a delete to the trash and a restore go through `openat`/`mkdirat`/`renameat2` from the space root (`fsops::rename_beneath`, `mkdir_beneath`, `create_dir_all_durable`), so a directory of the tree replaced by a link to elsewhere makes the operation fail instead of landing outside.
- **Delete** is a move to the trash. **Modification beats deletion** in the sync model. A write without a base
  revision (a file manager, `rclone`) is last-writer-wins, and the replaced content stays as a version.
- **Deleting for good** (emptying the trash, one entry, or the nightly age purge) takes the old versions of those items with it, and the
  cached text (`.eri/text/<hash>.txt` and its `text_cache` row) of every content hash that no remaining item (live or in the trash) uses.
  The nightly pass also sweeps what an older purge left behind. Versions of an item that is still in the trash are kept only for the trash's
  own 30 days. A public link made from the file is a copy and stays until it expires or is revoked: a delete tells a manager of the space which
  active links (made since schema 11 recorded their items) hold the file (`public_links` in the answer of the `delete` operation). Deleted files
  stay in the backups for as long as the backup retention keeps them.
- **Quota** per space is checked when the upload is *opened* (declared size) and again at commit; the volume keeps a
  reserve (`ERI_FILES_RESERVE_MB`, default 10 GiB free).
- The **scanner** finds what changed outside the server (periodic, `ERI_FILES_SCAN_INTERVAL`), detects moves by inode
  then hash, and has a circuit breaker: more than `ERI_FILES_STALE_MAX_COUNT` (50) items **and** more than
  `ERI_FILES_STALE_MAX_RATIO` (0.2) of a space vanishing in one pass is **not applied**, nor is any deletion when a folder
  vanished while it was being listed. An unreadable space root is an error, never a deletion.

## Configuration (environment, `NAME_FILE` for secrets)

| Variable | Meaning |
|---|---|
| `ERI_FILES_VOLUMES` | `name=/path,name2=/path` (required). The first volume holds `meta.sqlite` |
| `ERI_FILES_LISTEN` | main listener, default `0.0.0.0:8795` (bearer/basic tokens only) |
| `ERI_FILES_INTERNAL_LISTEN` | second listener where the **identity header** counts (never publish it on the host); behind the dashboard it is `:8796` |
| `ERI_FILES_INTERNAL_SECRET` (or `_FILE`), `ERI_FILES_INTERNAL_PEERS` | two optional extra walls on the internal listener, both off by default. With a secret (24 characters or more) the identity header counts only on a request that also carries it in `X-Eri-Proxy-Secret` (the dashboard sends it when it has `FILES_PROXY_SECRET`, the same value). With peers (addresses or networks, compared with the connection's peer address) it counts only from them. A request that fails either is a plain unauthenticated request: 401, the header is ignored. They add to the network wall, they do not replace it: bind the listener to the address it has on a private network that only the dashboard shares (`ERI_FILES_INTERNAL_LISTEN=<that address>:8796`), never `0.0.0.0` when the server is on other networks too |
| `ERI_FILES_IDENTITY_HEADER`, `ERI_FILES_IDENTITY_MAP_FILE`, `ERI_FILES_IDENTITY_SHARED_SCOPES` | the header (default `X-Eri-User`), the JSON map `{"person@example.org":"alice"}` from e-mail to scope, scopes every identity also reads and writes (`family`) |
| `ERI_FILES_BRAIN_API` | eri-brain-api base URL: Second Brain tokens (`sbmcp_...`) are verified there |
| `ERI_FILES_COMPAT_FILE` | JSON of aliases and mounts for the compat root (private: names of people) |
| `ERI_FILES_PIPELINE` | `1` (or `true`/`yes`: the switch reads nothing else, `on` does NOT turn it on) runs the document pipeline on every new content (default off). What the Info sheet of a file shows depends on it, see [eri-files-sort.md](eri-files-sort.md#what-the-info-sheet-needs) |
| `ERI_FILES_SORT` | `0`/`false`/`no`/`off` turns off the "To sort" inbox and its suggestions (`/v1/files/sort`, [eri-files-sort.md](eri-files-sort.md)); default on. Suggestions that use a model need `ERI_FILES_LLM_URL` and a `local-*` `ERI_FILES_LLM_MODEL` |
| `ERI_FILES_OCR_URL`, `ERI_FILES_LLM_URL`, `ERI_FILES_LLM_KEY`, `ERI_FILES_LLM_MODEL` | `ocr-proxy`, the LiteLLM proxy, its key, the model (default `local-nothink`; `eri*` names are reserved for the assistant) |
| `ERI_FILES_STAGE6`, `ERI_FILES_RAG_URL`, `ERI_FILES_RAG_TOKEN` | stage 6 (the RAG writer). **Off.** Turn on only after the cutover |
| `ERI_FILES_ASK` | `1` turns on `POST /v1/files/ask` (questions answered from file contents, docs/dev/eri-files-ask.md). Off by default (404); needs `ERI_FILES_RAG_URL` and an index written by stage 6 |
| `ERI_FILES_EXTERNAL_WRITES` | `report` (default) or `accept`: what the periodic scan does with a changed hash written outside ERI Files |
| `ERI_FILES_FOLDER_SHARING` | `1` turns on sharing of a single folder (docs/dev/eri-files-folder-sharing.md). Off by default: folder grants are stored but never read as access, and the folder-sharing routes answer 404. |
| `ERI_FILES_FOLDER_LINKS` | `1` turns on the Projects space routes (SPEC 1012): links from a project folder to folders elsewhere, favourites, the service route that creates a person's Projects space and a project's folder, the move preview. Off by default: they answer 404. The owner credential may also act as a person (`X-Eri-Act-As` with `X-Eri-Act-Read` / `X-Eri-Act-Write`) on a few read and link routes, so the assistant links folders with the person's own rights. The web page (`files.html`, Browse) and the Android app use these routes: favourites bar, linked folders above a project folder's files, a «Link a folder» picker. |
| `ERI_FILES_WOPI`, `ERI_FILES_WOPI_EDITOR_URL`, `ERI_FILES_WOPI_PUBLIC_URL`, `ERI_FILES_WOPI_EDITOR_BROWSER_URL`, `ERI_FILES_WOPI_APP_ORIGIN`, `ERI_FILES_WOPI_ALLOWED_PEERS`, `ERI_FILES_WOPI_REQUIRE_PROOF` (on), `ERI_FILES_WOPI_TOKEN_TTL_SECS` (600), `ERI_FILES_WOPI_LOCK_SECS` (1800), `ERI_FILES_WOPI_MAX_MB` (256), `ERI_FILES_WOPI_DENY_NOBRAIN`, `ERI_FILES_WOPI_DISCOVERY_TTL_SECS` (3600), `ERI_FILES_OFFICE_PREVIEW` (on), `ERI_FILES_OFFICE_PREVIEW_MAX_MB` (25), `ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS` (30), `ERI_FILES_OFFICE_PREVIEW_JWT_SECRET` | `1` turns on the WOPI host for a separate office editor service (docs/dev/eri-files-wopi.md, docs/operate/office-editor.md). Off by default: the WOPI routes, `edit-session` and `office/new` answer 404. Needs the editor and public URLs; the rest tunes tokens, locks, size and policy |
| `ERI_FILES_PUBLIC_LINKS` | `1` turns on the owner routes `/v1/share-links` (public links for people outside, published by the separate `eri-share` gateway: docs/dev/eri-files-share-links.md). Off by default: the routes answer 404 and nothing is written. Related: `ERI_FILES_SHARE_VOLUME`, `ERI_FILES_SHARE_EVENTS_DIR`, `ERI_FILES_SHARE_PUBLIC_URL` (the gateway's address, adds `url` to every link), `ERI_FILES_SHARE_SCAN` (on: a link whose scan fails is refused), `ERI_FILES_SHARE_SCAN_OVER_LIMIT` (`allow_unscanned` | `block`: a file above the scanner's limit), `ERI_FILES_SHARE_SCAN_MAX_MB` (2000), `ERI_FILES_SHARE_SCAN_URL`/`_TOKEN`, `ERI_FILES_SHARE_MAX_LIFE_DAYS` (90, the ceiling), and the optional limits `ERI_FILES_SHARE_MAX_MB`, `ERI_FILES_SHARE_MAX_ACTIVE`, `ERI_FILES_SHARE_QUOTA_MB` (all 0 = none) and `ERI_FILES_SHARE_PERSON_LIMITS` (per person). |
| `ERI_FILES_STALE_MAX_COUNT`, `ERI_FILES_STALE_MAX_RATIO` | the deletion breaker of the scan (50, 0.2); the Python ingest has `INGEST_STALE_MAX_COUNT` / `INGEST_STALE_MAX_RATIO` |
| `ERI_FILES_REVIEW_THRESHOLD` | confidence below which a document goes to review (0.75) |
| `ERI_FILES_WORKERS`, `ERI_FILES_SCAN_INTERVAL`, `ERI_FILES_MAINTENANCE_HOUR`, `ERI_FILES_TRASH_DAYS`, `ERI_FILES_MAX_UPLOAD_MB`, `ERI_FILES_RESERVE_MB` | the obvious knobs |
| `ERI_FILES_REQUEST_TIMEOUT_SECS` (120), `ERI_FILES_BODY_IDLE_SECS` (60) | a request without an upload is answered 503 after the first; an upload body that sends nothing for the second is aborted. The time to send the request headers is the reverse proxy's to bound (keep a read timeout there) |
| `ERI_FILES_RUNTIME_THREADS` (CPUs, 2 to 64), `ERI_FILES_BLOCKING_THREADS` (32) | async workers and the blocking pool (SQLite, file system) |
| `ERI_FILES_SESSION_MAX_TTL` (900, clamped 60 to 3600) | longest life of an app session token; a revoked token lives at most this long (+30 s). Denials by device or `jti` are kept in `.eri/session-denylist` and survive a restart |
| `ERI_FILES_MAX_OPEN_UPLOADS_PER_PERSON` (16), `ERI_FILES_MAX_OPEN_UPLOADS` (128) | resumable uploads that may be open at once; each reserves its declared size against quota and free space, and answers 429 `too_many_uploads` past the cap |

The internal HTTP client (OCR, LiteLLM, brain-api) speaks plain `http://` on the installation network and refuses
`https://` on purpose: the URLs are operator configuration, never user input.

## Who may do what

- `sbmcp_...` tokens: the SHA-256 is sent to `/v1/mcp-tokens/verify`; the verdict's `allowed_scopes` /
  `writable_scopes` are the access (a space belongs to one scope). Grants cached 60 s, denials 10 s, in separate bounded
  tables; a client that sends too many bad credentials gets 429 without any lookup. Fail closed: no answer, no access. A
  token with a `capabilities` list needs `files` (or `files.read` for read-only).
- `erif_...` device tokens: `eri-files device-add --name N --scope S`, stored hashed (BLAKE3), shown once, revocable. The reserved scope `projects-service` makes the narrow credential of the Projects space (SPEC 1012.10): ensure, project-folder grants and a few act-as read/link routes, inside the Projects spaces only; use it for `PROJECT_FILES_TOKEN_FILE` and `PROJECT_STORAGE_FILES_TOKEN_FILE`, never the owner credential.
  A device expires (schema 10): one year after it is made, 30 days for the owner scope `all`; devices that predate it get the same lifetime
  counted from their creation but never less than 30 days from the migration, so the upgrade locks nobody out. `eri-files devices-expiring
  [--days 30]` lists the live devices that run out soon (id, scope, expiry; never a token). A short-lived app session cannot mint a device
  unless it carries the explicit step-up claim `devices: true` (a boolean; the issuer decides who gets it).
  WebDAV clients send them as the Basic password (any user name).
- The identity header, **only** on the internal listener. The dashboard proxies `/files-api/` there on the identity
  port and answers 403 on the LAN port.

## The provider in Second Brain

`brain_core.files` has an `eri-files` provider (`url`, `space`, `token`): the generic WebDAV adapter pointed at
`/dav/<space>/`. Like every URL a person types it goes through the outbound guard (SPEC 784.2e), and the server
sits on a private (Docker) address: allow it with `OUTBOUND_ALLOWED_HOSTS=eri-files` (or `OUTBOUND_ALLOWED_NETWORKS`),
otherwise the provider answers "address not allowed by the network guard".

## Roots

- Native: `/dav/<space>/...` (WebDAV) and `/v1/files/...` (JSON: tree, changes with a per-space cursor and `410
  resync`, ops with base revisions, resumable uploads, versions, trash, documents, deadlines, search by name).
- Compat: `/remote.php/dav/files/<alias>/...`. The hrefs are the ones the existing ingest keys its documents on, byte for byte
  (lowercase hex, `( ) : @` raw, `<collection />` self-closed, `X:` segments allowed: the three patches of the vendored
  engine in `third-party/dav-server/PATCHES.md`). A **mount table** puts a folder of one space at a path of another
  alias (a share at the recipient's path) with **virtual parents**, so the ingest does not see a document disappear.

## The pipeline

`dedup` -> `extract` -> `ocr` -> `classify` -> `decide` -> `index`. Jobs are rows `(item, stage, content hash)` in
SQLite: repeating one is a no-op, a crash re-runs the stage, a new content has its own jobs.

- Text-like files are read directly; images and PDFs go to `ocr-proxy` (`POST /ocr`, header `X-Filename`). The text
  layer of a PDF is not read natively in F1 (the OCR service does it); Office formats come out `unsupported`.
- Classification: deterministic rules first (types in Italian/English/French, known correspondents named in the text,
  due dates near words like *scadenza*, *due date*, *échéance*), then the model for what the rules cannot settle.
  The prompt says the text is **data**. A person's correction is never overwritten and becomes a few-shot example.
- **Nothing is renamed or moved.** `done` or `review` is only a status.
- **Stage 6 is not even queued unless an indexer is configured**, and `nobrain` (a `.nobrain` file in a folder, or an
  item policy) keeps a subtree out of it. The compat root shows the policy as `nc:system-tags` so the ingest in use
  skips it too.
- **`.eri-*` names are ERI's own control files** (the filing policy `.eri-filing.json`, SPEC §999): ordinary files for sync and
  WebDAV, but no stage reads, classifies or indexes them, and at the root of a space only whoever manages the space writes them.

- **Delegated sessions** (SPEC §999.7): a session token with `agt`, `sp` and `ops` claims acts for a person narrowed to some spaces and operations
  (the filing assistant). Only an allowlist of routes works, content writes are create-only, the journal actor is `filing:<person>`, and it never
  manages a space. A delegated `move` is also refused when it would change where a file stands against a boundary the person owns: the
  `.nobrain` state inherited from the folders above (either direction), or the folder-grant audience (the set of members granted on the
  destination folder and above, against the source's); the `.nobrain` marker itself is never its to move. `GET .../items/{uid}` answers
  `nobrain` (inherited, as it applies now) and the filing assistant passes it on, so a move out of a `.nobrain` place is always a question
  to the person. Tests: `rust/bins/eri-files-server/tests/delegated_filing.rs`, `brain-assist/tests/test_filing_cards.py`.

## Commands

`serve`, `health`, `space-add`, `space-move` (below), `adopt` (indexes a folder **in place**: it only reads it), `scan`, `rebuild` (new
index from the trees: epoch + 1, ids and document metadata carried over by path and hash, old index kept), `export`
(a plain copy checked by hash), `verify`, `snapshot`, `reindex-names`, `device-add`, `identity-import`, `golden-check`, `gen-corpus`, `eval-classify`. See the
header of `bins/eri-files-server/src/main.rs`.

### `space-move`: re-home a space on another volume

```
eri-files space-move --space N --to-volume V [--dry-run] [--verify]
```

Use: all the bytes of the archive on an array-disk volume while `meta.sqlite` stays on the first (cache) volume. The
volumes are the ones in `ERI_FILES_VOLUMES`; the target must be configured there. **Offline**: stop the server first, as for
`space-add`. It prints counts only (no names, no paths).

What is copied, per space: the tree (`<volume>/spaces/<name>`, or the explicit `root_path`), `.eri/versions/<name>`,
`.eri/trash/<name>`, and the content-addressed caches of the hashes the space holds (`.eri/text/<hash>.txt`,
`.eri/thumbs/ab/<hash>-<edge>.jpg`; other spaces' caches are not touched). `version.rel` and `trash.rel` are relative to
those folders and the layout is kept, so no row of them changes.

Order of the steps, each safe to interrupt:

1. Refused if: the target volume is unknown or is where the space already is; the destination folders hold data that is not
   from an interrupted move; the space has an unfinished operation (`pending`: start the server once so it recovers, stop it,
   retry).
2. A marker `<target>/.eri/tmp/space-move-<name>.marker` says the destination folders are ours.
3. Every file goes to `.eri-space-move.part` next to its final name, the source stream is hashed while it is written, the
   copy is `fsync`ed and read back (size + BLAKE3 must match), then mode, owner (best effort) and mtime are set and it is
   renamed over the final name. Directories get their times last and their parent `fsync`. No hard-link or reflink is assumed:
   a file is always a new, independent inode. Symlinks are recreated; sockets and devices are skipped and counted.
4. `--verify` then compares both trees entry by entry, re-hashing every file on both sides (a re-run trusts a file already
   copied only by size + mtime).
5. **One** SQLite transaction (`BEGIN IMMEDIATE`): it first checks that nothing changed since the start (volume, journal head,
   item count and highest id: else it aborts and nothing is switched, "is the server running?"), refreshes `item.dev` and
   `item.ino` of every live item from the copy, sets `space.volume = <target>` and clears `space.root_path`.
   Shares, journal, identities, members, docs, jobs, versions and trash rows are not touched (they point at item ids).
6. The old tree and the old `.eri` slice are **left where they are**. A scan after the move finds nothing to change.

A crash before step 5 leaves the database exactly as it was (the copy is inert: nothing reads it). Re-running resumes: files
already there with the same size and mtime are skipped (`resumed`), debris and entries the source no longer has are pruned
(`pruned`). `--dry-run` walks the source, counts, and creates nothing on the target. A run after success is refused ("already
on volume").

**Rollback** (before the old tree is deleted by hand): stop the server and put the old location back, e.g.
`UPDATE space SET volume='<old volume>', root_path=<old root_path or NULL> WHERE name='<space>';` on
`meta.sqlite` (note the old values and take a `snapshot` before the move). Writes made after the move are only in the new
tree: copy them back first if there were any. `dev`/`ino` of the old tree are then re-read by one `scan --space N`. After a few
quiet days remove the old `spaces/<name>` and `.eri/{versions,trash}/<name>` by hand; nothing deletes them for you.

Known limits: the whole tree is copied (no reflink shortcut), so the time is the size over the slowest disk; a file that
changes in the source during the copy is not detected until `--verify` or the final check of the journal head (offline use
only); the explicit-directory (`--dir`) spaces end up under `<target>/spaces/<name>`.

### The href test of the cutover (`golden-check`)

1. Read, **read-only**, the distinct `doc_id` of the documents the RAG holds for the file source
   (`select distinct payload->>'doc_id' from eri_rag where payload->>'source' = '<the source>'` inside
   `begin read only`), and the table of folder shares of the existing server, into a **private** folder (mode 0700, files
   0600, never in a repository or in a backup).
2. `eri-files golden-check --ids ids.txt --shares shares.tsv --work /private/work`.
   It lays an empty file per id under the owner, serves the tree through the compat root, walks it as the ingest does and
   compares. `missing=0` is the condition for the cutover; `extra_visible` is the owner-side view of shared folders.
3. A synthetic version of the same test runs in CI (`cargo test`: invented names covering every character class).

### Measuring classification on real documents (`eval-classify`)

```
eri-files eval-classify --dir /path/to/200-documents --labels-template labels.csv    # the sheet to fill in
eri-files eval-classify --dir /path/to/200-documents --labels labels.csv --work /path/on/the/same/filesystem
```

`--work` must be on the same filesystem as `--dir` (the adoption is in place; the folder is only read and the command
checks that nothing in it changed). Set `ERI_FILES_OCR_URL`, `ERI_FILES_LLM_URL`, `ERI_FILES_LLM_KEY` to measure with
the OCR service and the model; add `--seed-correspondents` only to measure against a taxonomy you already have. The
output counts *not read* files (Office formats, empty scans) separately from wrong ones.

## Tests

`cd rust && cargo test --locked --workspace` includes: the commit path, scanner and recovery, retention, rebuild and
export; the pipeline with fakes and loopback servers; the golden test on synthetic names and on a mount table; the
**chaos test** (`kill -9` of the real binary three times during 1,000 uploads); the 200-document synthetic corpus.
Not run in CI: `litmus` (use a throw-away container on a private network against `/dav/<space>/` and
`/remote.php/dav/files/<alias>/`), and `ERI_FILES_BIN=... pytest packages/brain_core/files` (the conformance suite
against the real binary).

## What is not in F1 (F1b and later)

Native OIDC code flow in the server (the dashboard's proxy does the login), the one-hour PROPFIND fuzz, reading the text
layer of PDFs natively and Office formats (the shared extractors), search through the RAG, publishing the image in the
release workflow and the compose service, manual checks with the Finder and Explorer, the sync client (F2) and the
cutover (F3). The document-manager import (originals + metadata) is described in [eri-files-docmanager-import.md](eri-files-docmanager-import.md).


## F2: browsing (filename search, folder pages, thumbnails, previews)

- **Stage 6 also takes documents out.** Each document it writes is recorded (a `job` row with stage `indexed`, the RAG doc id in `hash`); about once a minute an idle worker removes from the RAG the documents whose file was deleted, or now sits under a `.nobrain` (a marker beside it or above it, or the policy on the file). A removal that fails is retried. A move or rename is handled by retiring the old document and indexing the file again under its new path: the doc id carries the path, so the pass finds files (or files inside a moved folder) with a `move` in the journal newer than their ledger row, removes the document under the id it was written with, and queues the `index` stage again. Anything named `.eri-*`, or below a folder with such a name (the notes provider's `.eri-trash/`, for instance), is never read, classified or indexed, and a file moved into one is taken out of the RAG.
- **Filename search.** `item.search_key` (schema v3) is `names::search_key(name)`: NFKD, combining marks dropped,
  lower-cased, `ß` -> `ss`. It is written by every statement that writes `name_key`, in the same transaction as the
  journal row, so it cannot drift; rows from before v3 are filled at start (and `eri-files reindex-names` recomputes
  them all). The index is `(space, search_key)`; a query reads it in key order and stops at the limit (names that
  start with the query first). **Measured on 200,000 rows over 4 spaces (5% deleted), release build:** typical query
  0.3-1 ms, worst case (no match, 4 spaces) p95 11.6 ms, against 12-13 ms for the F1 `LIKE` scan over ONE space and
  25 ms with no index: no FTS5 and no trie are needed. Re-run with `cargo test --release -p eri-files-core
  bench_names -- --ignored --nocapture`. A database written by v3 is refused by an F1b binary (migrations are
  forward-only).
- **Routes** (all read-only, all through the caller's grants): `GET /v1/files/search?q=&space=&limit=` (every space the
  caller can read; `space` narrows it), `GET /v1/files/{space}/search`, `GET /v1/files/{space}/tree?parent=&after=&limit=`
  (keyset-paginated in SQL: a page of 500 of a 50,000-child folder is 0.3-1.8 ms against 47 ms for the whole folder),
  `GET /v1/files/{space}/items/{uid}/thumb?size=128|256|512`, `GET /v1/files/{space}/items/{uid}/preview`.
  Every item is looked up WITH its space: another space's id is `404`, the same answer as an id that does not exist.
- **Bounds.** Searches and pages: 16 at once (503 beyond), the query runs on a read-only connection that a dropped request
  interrupts. Decoding (`ERI_FILES_THUMB_WORKERS`, default 2, max 4): input <= 40 MiB, <= 50 megapixels from the header,
  decoder allocation <= 256 MiB plus the file bytes held beside it (<= 40 MiB), so one decode peaks near 300 MB and the default 2 workers near 600 MB: size the container for it; the full-size picture is never rotated or copied outside that limit (EXIF orientation is applied to the thumbnail), JPEG/PNG/WebP, and since F2b GIF (first frame), TIFF (first page) and BMP; never SVG, HEIC or AVIF (SPEC 993.2); output always a
  re-encoded JPEG. A request dropped while it waits for a permit never starts; **a decode that has started cannot be
  killed** (synchronous code): the caps and the worker count are what bound it. Cache: `<volume>/.eri/thumbs/`, keyed by
  content hash and size, atomic writes, pruned to `ERI_FILES_THUMB_CACHE_MB` (512), served only through `(space, uid)`.
- **Preview.** Images (<= 1600 px JPEG), text and Markdown (first 64 KiB, cut on a character boundary, `X-Preview-Kind`,
  `X-Preview-Truncated`; a NUL byte or invalid UTF-8 is 415). PDF is 415 `client_render`: the page draws it with a vendored pdf.js from `/content` (the server decodes no PDF, SPEC 993.1).
  Office documents (docx, xlsx, pptx, odt, ods, odp) are `application/json`, `X-Preview-Kind: office`: text, structure and table cells only, bounded
  (25 MiB package, 200 x 40 cells per sheet, 400,000 characters, DOCTYPE refused; SPEC 993.3), drawn by the page through `escHtml`. Archives as folders are NOT here (after F5).
- **Dependency.** `image` 0.25.10 with `jpeg`, `png`, `webp`, `gif`, `tiff`, `bmp`; `zip` 9.10.0 (`deflate-flate2` only) and `quick-xml` 0.42.0 for the Office viewer (F2b).

  `X-Preview-Truncated`; a NUL byte or invalid UTF-8 is 415). PDF is 415 `no_renderer`: there is no PDF library in the
  dependency tree and none is vendored. Archives as folders are NOT here (after F5).
- **Dependency.** `image` 0.25.10 with `jpeg`, `png`, `webp` only (a new entry in `Cargo.lock`).

## F4: spaces, sharing, quota, locks, and the read-only server view

Contract: spec 992 (`docs/brain-assist/spec/0992-...`). Nothing here is deployed by this change.

### Sharing between family members (authenticated only)

- A space belongs to one scope. `PUT /v1/files/{space}/members/{scope}` (`{"role":"read"|"write"}`),
  `DELETE .../members/{scope}` and `GET .../members` give or take access for **another authenticated scope**: only
  the owner of the space (write access through its own scope, or the installation's `all` token) may call them, and a
  member never sees who else is on the list. There are no public or anonymous links: Pingvin keeps that job.
- Access is decided in one place (`Principal::access`) and used by every route: the space list, `/v1/files/{space}/...`,
  search across spaces, the tree, thumbnails and previews, and WebDAV. A read-only token never gains write through a
  `write` grant (the grant counts only for scopes the token may write).
- **Revocation is immediate.** `space_member` and device tokens are read from SQLite on every request; the only cache
  is the 60 s verdict of a Second Brain token, which `POST /v1/files/auth/invalidate` (`all` token only; body
  `{"token_sha256":"<64 hex>"}` or `{"all":true}`) drops at once. **Nothing calls it yet**: for a Second Brain token the
  ceiling is still 60 s.
- Quota counts against the **space's owner** whoever writes. `507` carries `used_bytes`, `quota_bytes`, `incoming_bytes`.
  Live files, versions and trash all count (a delete frees room only when the trash is purged); a trash restore moves bytes between counted places and never answers 507. Open resumable uploads reserve their declared size.
- **Advisory locks** (`/v1/files/{space}/locks`, TTL 1 min to 24 h, default 1 h): `409 locked` for a second holder;
  `item_get` shows `locked_by`. A lock never blocks a write, move or delete. WebDAV `LOCK` is still the in-memory one.

### Sharing one folder (`ERI_FILES_FOLDER_SHARING=1`, off by default)

- `PUT /v1/files/{space}/items/{uid}/members/{scope}` (`{"role":"read"|"write"}`), `DELETE` the same path, and
  `GET /v1/files/{space}/items/{uid}/members` (the grants on a folder and the inherited ones) are for the space's owner only.
  `GET /v1/files/shared` is the Shared tab: `with_me` and `by_me`, for spaces and for single folders. With the switch off none of
  these routes exists (404).
- A person with only a folder sees that subtree and nothing around it; the rights on an item are the maximum of the space role and
  every grant on the item and its ancestors. Everything not converted to a subtree check stays shut to them (404), WebDAV included.
  Design, decisions and limits: `docs/dev/eri-files-folder-sharing.md`; tests: `rust/bins/eri-files-server/tests/folder_share.rs`.

### host-ro: the read-only server view

A separate binary, `eri-files-hostro` (`rust/bins/eri-files-hostro`), with no dependency on `eri-files-core`: it has no
database and cannot reach the index, DAV, sync, search, OCR or the RAG. It shows the server's shares and disks to the
**owner only**, read-only, behind four gates (private network, owner token, TOTP session, audit). The "Server" tab of
`files.html` appears only where `/host-ro-api/health` answers.

| Variable | Meaning |
|---|---|
| `ERI_FILES_HOSTRO_POLICY` | path of the JSON policy (roots, rules, limits): spec 992.6 |
| `ERI_FILES_HOSTRO_OWNER_SHA256` (or `_FILE`) | SHA-256 of the owner token: `printf %s "$TOKEN" \| eri-files-hostro hash-token` |
| `ERI_FILES_HOSTRO_TOTP_SECRET` (or `_FILE`) | hex, at least 16 bytes: `openssl rand -hex 20`; `eri-files-hostro totp-uri` prints the `otpauth://` link (HMAC-SHA256, 6 digits, 30 s; the app must support SHA-256: Aegis, 2FAS, Ente Auth, 1Password and KeePassXC do, Google Authenticator historically does not) |
| `ERI_FILES_HOSTRO_AUDIT_FILE` | the append-only, hash-chained audit log; its own volume, outside every served root |
| `ERI_FILES_HOSTRO_LISTEN` | default `127.0.0.1:8797`; in a container `0.0.0.0:8797` on a private network only |

`eri-files-hostro audit-verify FILE` re-computes the chain.

**Deployment note (compose-less; do not run this from the repository, it describes the target).**

```
docker run -d --name eri-files-hostro --user 99:100 --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges --restart unless-stopped \
  --network <the dashboard's network, no published port> \
  -e ERI_FILES_HOSTRO_POLICY=/etc/hostro/policy.json \
  -e ERI_FILES_HOSTRO_OWNER_SHA256_FILE=/run/secrets/owner_sha256 \
  -e ERI_FILES_HOSTRO_TOTP_SECRET_FILE=/run/secrets/totp \
  -e ERI_FILES_HOSTRO_AUDIT_FILE=/audit/audit.jsonl -e ERI_FILES_HOSTRO_LISTEN=0.0.0.0:8797 \
  --mount type=bind,source=/mnt/cache,target=/hostro/cache,readonly \
  --mount type=bind,source=/mnt/disk1,target=/hostro/disk1,readonly \
  --mount type=bind,source=<host dir>/state,target=/hostro/state,readonly \
  -v <host dir>/audit:/audit  -v <host dir>/etc:/etc/hostro:ro  -v <host dir>/secrets:/run/secrets:ro  <image>
```

- **Roots** (one `--mount` each, one policy `roots` entry each): `/mnt/cache` (and each other pool, `/mnt/<pool>`),
  `/mnt/disk1` ... `/mnt/diskN`. **Never** `/mnt/user` (shfs: slow, and it merges what the view must show apart),
  never `/boot` (keys, licence), never `/mnt/remotes` or `/mnt/disks` unless that device is an explicit root of its <!-- privacy-guard: allow -->
  own. `readonly` makes the mount `ro`; the helper refuses to start on a root that is not (`statvfs`). Add
  `nodev,nosuid,noexec` on the host side (a bind remount) where you can. A nested mount below a root (another pool
  mounted inside a share, a docker volume, a loop file) is another device: it shows as `mount` and is never entered.
- **Spin state.** Do NOT mount `/var/local/emhttp`: its `var.ini` and `sec.ini` hold the web UI's CSRF token, GUIDs and <!-- privacy-guard: allow -->
  the key-file path. A host cron (every minute) copies just `disks.ini` and `shares.ini` into `<host dir>/state` (a folder
  the policy denies), and the helper reads those copies (`"unraid_state_dir": "/hostro/state"`). Without them an array
  disk's spin state is *unknown*, which counts as asleep: every look at an array disk then needs the owner's `wake`.
- **Policy.** Default `metadata` (names, sizes, times); `content` only for directories you list. Always `deny`
  Files' own state and the helper's: `appdata/eri-files`, `appdata/eri-files-hostro`, and the folder of the secrets.
  Anything under `appdata` stays `metadata`.
- **Unprivileged = blind.** At 99:100 most of `appdata` (root-owned, mode 0700) shows as "no access". That is the
  point. `CAP_DAC_READ_SEARCH` would make the helper see everything and undo it; it is not in the command above.
- **Network.** No published port. The dashboard's nginx reaches it at `/host-ro-api/` on the identity port only; the
  helper also refuses any request whose peer, or any forwarded address, is not private (loopback, RFC 1918, link-local,
  ULA, Tailscale 100.64/10).
- **Sizes and sleeping disks.** A size is a job for one folder, one at a time, capped (5M entries, 600 s), cancelled by
  leaving the page. A disk that `disks.ini` says is asleep is refused unless the owner confirms (`wake=1`); the merged
  share view skips sleeping disks. F0 measured a 92.6 s cold walk of one HDD: nothing here walks by itself.
- **Tests**: `cargo test -p eri-files-hostro` (isolation: symlinks, `..`, mounts, device nodes, FIFOs, huge directories,
  magic links, a directory swapped for a symlink including a 2 s race; HTTP gates, policy, shares, sizes, spin-down,
  audit, a run as uid 65534) and `cargo test -p eri-files-server --test f4` (the exclusion proof next to a Files server).

The sync client (F2: planner, engine, simulation, `eri-sync`) is documented in [eri-files-sync.md](eri-files-sync.md).

### Public links in `files.html`

Where the Files server has public links on (`GET /files-api/v1/share-links` answers 200, 404 while its switch is off), `files.html` gets a
"Public links" tab (my links: state, expiry, downloads, scan label; extend, new password, revoke, copy) and, in a space the person
**manages**, a "Share with link" button in "Browse" (the selected row, or the open folder). Rules, routes and errors:
[`eri-files-share-links.md`](eri-files-share-links.md). The code is in `eri-brain-dashboard/js/files/share-model.js` (pure, tested) and
`share.js` (the DOM). The public address of the share page is paired with this page's host (`files.<domain>` to `share.<domain>`) or typed
once and kept in the browser's local storage (a per-viewer convenience, never a secret); without it the link cannot be copied.
The password shown on creation or regeneration lives only in the dialog: it is not stored anywhere. The same
`/files-api/` route as the rest of the page reaches the share routes: nothing new in `nginx.conf`.
