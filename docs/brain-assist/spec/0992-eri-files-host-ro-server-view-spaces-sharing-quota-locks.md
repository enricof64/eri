## 992. ERI Files F4: the read-only server view (`host-ro`), space membership, quota and advisory locks (2026-12-20, branch `feat/eri-files-f4`)

**Implemented (F4).** Two things that share a release and nothing else. Part A (992.1 to 992.12) lets the owner browse the
whole Unraid server (array disks, cache pools, shares) from ERI Files **read-only**, through a separate unprivileged helper
that has no access to the Files index. Part B (992.13 to 992.17) is the server-side half of plan F4: family sharing between
authenticated members with immediate revocation, a per-space quota with a defined 507, and advisory locks with a TTL. Code:
`rust/bins/eri-files-hostro` (helper), `rust/crates/eri-files-core` (`members.rs`, `locks.rs`, migration v4),
`rust/bins/eri-files-server` (access checks, routes), `eri-brain-dashboard/js/files/server.js` (the "Server" tab).
The deployment note is `docs/dev/eri-files.md`. Nothing here migrates Nextcloud or Paperless, writes `source=files` into
the RAG index (stage 6 stays off) or touches a client.

### 992.1 Goal and non-goals (part A)

The owner can open ERI Files, go to **Server** and see: the logical shares (`Enrico`, `appdata`, `media`...), where each
one physically lives (cache pool, array disk N), the folders and files of any approved root, sizes **on request**, and a
preview of a file **only where an explicit directory policy allows content**.

Not goals: writing, renaming, deleting, uploading; sync; sharing with other people; search; OCR; RAG; thumbnails of
anything; any persistent index or cache of names or sizes; reading `/mnt/user` (shfs) for anything heavy.

### 992.2 Threat model

| # | Threat | Control |
|---|---|---|
| T1 | The internet-facing Files process is compromised and used as a door to the whole server | The helper is **another binary, another container, another uid, another listener**. It does not link `eri-files-core` or any DB code. The Files process holds no helper credential: the browser talks to the helper through the dashboard's reverse proxy; Files is not on the path |
| T2 | A stolen Second Brain token or Files `all` token reads the server | The helper knows none of them. Its only credentials are the **owner token** (a secret only the helper's config holds a SHA-256 of) and a TOTP second factor that mints a short session (992.4) |
| T3 | Path escape: `..`, absolute paths, symlinks planted in a share, a directory swapped for a symlink between two calls | Every request resolves from an approved root descriptor with `openat2(RESOLVE_BENEATH \| NO_SYMLINKS \| NO_MAGICLINKS \| NO_XDEV)` in ONE syscall; a path string is never reused between calls (992.5) |
| T4 | Crossing into another filesystem (a nested mount, a bind mount of `/`, a docker volume, a loop mount) or recursive bind mounts | `RESOLVE_NO_XDEV` fails the open with `EXDEV`; the entry is reported as `mount` and never entered or sized |
| T5 | Opening something that does side effects or blocks (FIFO, device node, socket) | Entries are `lstat`ed and reported by type; files are opened `O_NONBLOCK\|O_NOCTTY\|O_NOFOLLOW`, then `fstat`ed, and anything that is not a regular file is closed unread. The deployment mounts are `ro,nodev,nosuid,noexec` |
| T6 | Secrets under appdata (`.env`, keys, databases, tokens) leak through a content preview | Default mode is **metadata** (names, sizes, times). Content only where a policy rule says `content` for a directory. Filename blacklists are NOT a control and the helper does not have one |
| T7 | Whole-disk reads wake every spun-down HDD and make the array crawl (a cold walk took 92.6 s in F0) | No scan ever starts by itself. Sizes are explicit jobs, one at a time, capped in entries and seconds, cancellable. A spun-down disk (from `disks.ini`) is refused unless the request says `wake=1`; a disk whose spin state **cannot be read** (no state directory, no entry) is treated as asleep, so a missing file never wakes the array |
| T8 | A filename index of the server appears somewhere (index, journal, RAG, sync, DAV) | There is no code path: the helper has no database, writes only the audit log, caches nothing on disk, and its sizes live in memory. Files has no knowledge of the roots (992.11) |
| T9 | Brute force of the second factor, replay, session theft | 5 wrong codes (given with the correct owner token) in 5 minutes lock re-authentication for 5 minutes; a wrong token never counts, so nobody can lock the owner out by guessing; a TOTP counter is accepted once; sessions are random 256-bit, in memory, 15 minutes absolute, 8 at most, bound to the peer address |
| T10 | Use from outside the private network, directly or through a proxy that forwards a public client | The peer address and every address in `X-Forwarded-For`, `Forwarded`, `X-Real-IP` and `CF-Connecting-IP` must be loopback, RFC 1918, link-local, ULA or Tailscale CGNAT (100.64/10). Anything else is 403, audited |
| T11 | Nobody can tell what was read | **Every** call, allowed or refused, is written to an append-only, hash-chained JSONL audit log **before** the answer is sent; if the log cannot be written the call fails (503) |
| T12 | Resource exhaustion: a directory with millions of entries, deep trees, many requests | Listings are cursor-paged and capped (`dir_max_entries`), previews capped (`read_max_bytes`), depth 64, one size job at a time, 16 requests in flight |

### 992.3 Architecture

```
browser (files.html, tab Server)
   |  same origin, identity port of the dashboard only, private network
   v
nginx (dashboard)  --/host-ro-api/-->  eri-files-hostro :8797      (own container, uid 99:100, no capabilities)
                                          |   read-only bind mounts: /hostro/cache  /hostro/disk1 ... (ro,nodev,nosuid,noexec)
                                          |   read-only: /hostro/state (COPIES of disks.ini and shares.ini; optional)
                                          v   writes: only the audit file (its own volume)
eri-files (Files server)   -- knows nothing of the helper, shares no volume with it
```

The helper is stateless apart from memory (sessions, size jobs) and the audit file. Restarting it loses nothing.

### 992.4 Access: four independent gates

1. **Network**: peer and forwarded addresses private (T10).
2. **Owner capability**: `Authorization: Bearer <owner token>`; the helper compares the SHA-256 (constant time) with
   `ERI_FILES_HOSTRO_OWNER_SHA256` (or `_FILE`). A Second Brain token, a Files device token, an `all` token and the identity header
   of the dashboard are **not** the owner capability and get 401. A missing file means the helper refuses to start.
3. **Re-authentication**: `POST /v1/ro/session {"code":"123456"}` with the bearer token. The code is a TOTP (RFC 6238,
   HMAC-SHA256, 6 digits, 30 s, window +-1; the authenticator app must support SHA-256: Aegis, 2FAS, Ente Auth, 1Password and
   KeePassXC do, Google Authenticator historically ignores the algorithm and would show wrong codes) from the secret in `ERI_FILES_HOSTRO_TOTP_SECRET` (or `_FILE`). It returns a session id,
   valid 15 minutes absolute, bound to the peer address. Lockout and replay as in T9.
4. **Every data call** needs both the bearer token and `X-Ro-Session`. `DELETE /v1/ro/session` ends it.

### 992.5 Path resolution (the isolation boundary)

* At start each root path is opened once (`O_DIRECTORY\|O_NOFOLLOW`) and its device is recorded. The helper **refuses to
  start** if `openat2` is unavailable (it never falls back to string paths), if a root is not a directory, if a root is
  writable (`statvfs` without `ST_RDONLY`, unless the policy says `"require_readonly": false`, used only by tests), or if it
  runs as uid 0 (unless `"allow_root": true`).
* A request path is `root` plus a relative path. The relative path is split on `/`; empty, `.` and `..` components, NUL,
  components longer than 255 bytes and more than 64 components are rejected before any syscall (400).
* The open is one `openat2(root_fd, rel, flags, RESOLVE_BENEATH|NO_SYMLINKS|NO_MAGICLINKS|NO_XDEV)`. Because the kernel
  refuses a symlink anywhere in the walk, the textual path IS the real path (apart from renames, 992.12).
* Files: `O_RDONLY\|O_NOFOLLOW\|O_NONBLOCK\|O_NOCTTY\|O_CLOEXEC`, then `fstat` must say regular file.
* Directories: `O_RDONLY\|O_DIRECTORY\|O_CLOEXEC`; entries are named by `readdir`, typed by `fstatat(AT_SYMLINK_NOFOLLOW)`
  on the directory descriptor (one component, no path). A directory whose device differs from the root's is `mount`.
* Names that are not UTF-8 are listed lossy and flagged `unaddressable` (they cannot be named in a request).
* `EACCES` is reported as `denied` for the entry or directory; the helper never tries to widen its own rights.

### 992.6 Policy file (JSON, `ERI_FILES_HOSTRO_POLICY`)

```json
{
  "version": 1,
  "require_readonly": true,
  "default_mode": "metadata",
  "unraid_state_dir": "/hostro/state",
  "limits": { "list_page_max": 1000, "dir_max_entries": 200000, "read_max_bytes": 4194304,
              "size_max_entries": 5000000, "size_max_seconds": 600, "session_ttl_seconds": 900 },
  "roots": [
    { "name": "cache", "path": "/hostro/cache", "kind": "cache", "disk": "cache", "label": "NVMe pool" },
    { "name": "disk1", "path": "/hostro/disk1", "kind": "array", "disk": "disk1", "label": "Array disk 1" }
  ],
  "rules": [
    { "root": "*",     "path": "Documents",         "mode": "content" },
    { "root": "cache", "path": "appdata",           "mode": "metadata" },
    { "root": "cache", "path": "appdata/eri-files", "mode": "deny" }
  ]
}
```

* Modes: `deny` (invisible: not listed, `stat` answers 404, no oracle), `metadata` (names, types, sizes, times),
  `content` (metadata plus `read`). Unknown keys, a root name used twice, a relative or `..` rule path or a rule for an
  unknown root make the file invalid and the helper refuses to start.
* A rule applies to a directory and everything below it. The **longest matching path wins**; on equal length the stricter
  mode wins (`deny` > `metadata` > `content`). With no rule the `default_mode` applies; it may not be `content` unless
  `"allow_default_content": true` is also present (a footgun guard).
* `roots[].kind` is `array` or `cache`; `disk` names the section of `disks.ini` (`disk1`, `cache`) for the spin state.
* Rules are read at start. A change needs a restart (the audit log records the policy hash at start).

### 992.7 API (all JSON; paths relative to the helper)

| Route | Meaning |
|---|---|
| `GET /health` | `ok` (no data) |
| `POST /v1/ro/session`, `DELETE /v1/ro/session` | open (bearer + TOTP) and close the session |
| `GET /v1/ro/roots` | roots with kind, label, disk, `spundown`, and whether the root is read-only |
| `GET /v1/ro/shares` | logical shares with their physical locations (992.10) |
| `GET /v1/ro/list?root=&path=&after=&limit=&wake=` | one page of a directory, sorted by name, cursor `after` |
| `GET /v1/ro/share/list?share=&path=&after=&limit=&wake=1` | the merged listing of a logical share across its locations, duplicates flagged |
| `GET /v1/ro/stat?root=&path=` | one entry |
| `GET /v1/ro/read?root=&path=&max=` | the first `max` bytes (policy `content` only), `nosniff`, sandboxed CSP, `attachment` unless text or a known image type |
| `POST /v1/ro/size?root=&path=&wake=` | start a size job (202); `GET /v1/ro/size/{id}`; `DELETE /v1/ro/size/{id}` cancels |
| `GET /v1/ro/audit?limit=` | the last lines of the audit log (this is audited too) |

Errors are `{"error":{"code","message"}}`: `unauthorized` 401, `forbidden` 403, `not_found` 404 (also for `deny`),
`bad_path` 400, `denied` 403 (the filesystem refused), `not_content` 403 (policy is metadata), `not_regular` 415,
`spun_down` 409 (pass `wake=1`), `busy` 429, `audit_failed` 503.

### 992.8 Sizes

A size is a job the owner asks for, per `(root, path)`; there is no "size of everything" call. One walk runs at a time
(a second `POST` answers `busy` 429 with the running job's id), on a dedicated thread that checks cancellation every 256
entries. It never crosses a mount (`NO_XDEV`), never follows a symlink, skips `deny` directories (counted in `skipped`),
stops at `size_max_entries` or `size_max_seconds` and says so (`state: "partial"`). The result carries `files`, `dirs`,
`bytes` (apparent) and `allocated` (blocks), and lives in memory for one hour (at most 256 jobs). A spun-down or unknown-state array disk is
refused (`spun_down`) unless `wake=1`; the Server tab asks the owner to confirm. Leaving the folder, locking, or closing the page
sends `DELETE /v1/ro/size/{id}` for the running job; the helper's own caps stop one that never hears it.

### 992.9 Audit log

`ERI_FILES_HOSTRO_AUDIT_FILE`, opened `O_APPEND`, one JSON object per line:
`{"seq","ts","peer","sid","action","root","path","result","bytes","prev"}` where `prev` is the BLAKE3 of the previous line
(the first line chains from the policy hash). `sid` is the first 8 hex of the session id, never the whole of it. Refusals
(`forbidden`, `unauthorized`, `denied`, `not_content`) are lines too. A line is written before the response body; a write
error fails the request. The file lives outside every volume the helper serves. Rotation is the operator's (logrotate
`copytruncate` breaks the chain on purpose: the new file starts again from the policy hash and the operator keeps the old one).
`eri-files-hostro audit-verify FILE` re-computes the chain.

### 992.10 Logical shares next to physical locations

Unraid's `/mnt/user/<share>` is the union of `<share>` on the cache pool and on the array disks. The helper never opens
`/mnt/user`. `GET /v1/ro/shares` lists, per root, the top-level directories (one `readdir` per root; a spun-down root is
skipped with `unknown: true` unless `wake=1`), groups them by name, and adds from `shares.ini` (when `unraid_state_dir` is
set, **no disk is touched**) the share's `useCache`, `cachePool`, `include`, `exclude`. The merged listing
(`/v1/ro/share/list`) reads the same relative directory in every location, joins by name and marks an entry
`duplicate: true` when a **file** of that name exists in more than one location (the stale copy a mover leaves behind), with
each location's size and mtime. It reads only the locations named in `locations` (default: only spun-up ones).

### 992.11 Exclusion from everything else

* **Structural**: `eri-files-hostro` depends on `axum`, `tokio`, `rustix`, `sha2`, `blake3`, `serde_json`, `percent-encoding`
  and `eri-config` (env parsing) and nothing else of ERI; in particular not on `eri-files-core`. The Files server links it
  only as a dev-dependency of its test crate. They share no database, volume or secret.
* **Tests** (`rust/bins/eri-files-server/tests/f4.rs`, the host-ro test): after browsing, previewing and sizing a tree with unique
  names through the helper, a Files server over its own volume has zero rows for those names in `item`, `search_key`,
  `doc_identity`, `journal`; the search finds nothing; `/dav` and `/remote.php/dav/files` list nothing of it; `spaces`
  lists no root; the changes feed is empty; and the Files router has no route under `/v1/ro` or `/host-ro-api`.
* The helper has no route to anything but the table in 992.7; it serves no static file and has no DAV, sync, share, OCR or RAG route.

### 992.12 Residual risks (accepted, written down)

* **Rename races**: the policy is evaluated on the textual path; a writer who can rename `public/` and `private/`
  between the check and the open could make the open land on the other directory. Whoever can do that already writes the
  share. `content` directories must hold only data the owner accepts to expose.
* **Hard links** inside one filesystem: a hard link in a `content` directory to a file elsewhere on the same disk is
  readable. Same precondition (write access).
* **Unprivileged = blind**: at uid 99:100 most of `appdata` (root-owned, 0700) shows as `denied`. Adding
  `CAP_DAC_READ_SEARCH` would make the helper see everything and undo the "unprivileged" property; it is the owner's call
  and is not in the default deployment.
* **`RESOLVE_NO_XDEV` and btrfs subvolumes / ZFS datasets**: they are other `st_dev` values on some setups and appear as
  `mount` entries that are not entered. A share on its own dataset is added as its own root.
* **Metadata is metadata**: file names and sizes of `appdata` are visible to the owner by design.
* **TOTP replay across a restart** inside the same 30 s window.

### 992.13 Space membership (part B)

The Files `space.scope` stays the **owner scope** of a space (a Second Brain scope: `alice`, `family`). New: a table
`space_member(space, member, role, granted_by, ts)` with `role` `read` or `write` (migration v4). A **member** is a scope
of an authenticated principal (its `subject`: the person a credential speaks for, which is also who a lock or a grant is attributed to; the credential's own name is only a label) (a Second Brain token's allowed scopes, a device's scopes, the identity header's scope). There
is no anonymous or link access: **no native public links** (Pingvin keeps that job).

Effective access of a principal to a space is the union of: the scope grants it already had (`can_read`/`can_write` on
`space.scope`, `admin`), and the rows of `space_member` whose `member` is one of its scopes (`write` implies `read`). One
function (`access`) answers it and every route uses it: the space list, `space_for` (all `/v1/files/{space}/...`), search
across spaces, the tree, thumbnails, previews and the WebDAV bridge (root listing, lookup, `write`). An item id of a space
the caller cannot read is "no such item" on every route, and the access check runs **before** any cache is consulted
(thumbnails). Membership management (`PUT /v1/files/{space}/members/{member}`, `DELETE ...`, `GET .../members`) needs
**ownership**: write access through the space's own scope (or `admin`); a member, even with `write`, cannot change the list
nor see who else is on it.

### 992.14 Revocation is immediate

`space_member` is read from SQLite on every request (a small indexed lookup), never cached in the process, so deleting a
row ends access on the next request. For the other two kinds of grant:

* a **device token** is already looked up (`revoked=0`) on every request;
* a **Second Brain token** verdict is cached 60 s (denials 10 s). `POST /v1/files/auth/invalidate` (admin only; body
  `{"token_sha256":"..."}` or `{"all":true}`) drops the cached verdict(s) at once, and the response says how many entries
  went. **Nothing calls it yet**: the Second Brain's revoke action does not, so for a Second Brain token 60 s is still the real
  ceiling. Only the membership and device-token paths are immediate today. Giving the Second Brain an `all` credential
  just to clear a cache would be worse than the 60 s, so a dedicated internal secret (HMAC, like the other internal
  webhooks) is the follow-up.

An upload opened while somebody was a member cannot be committed after the grant is removed (each call checks access).

### 992.15 Quota

* `space.quota_bytes` counts **live file bytes plus the version history plus the trash** of the space (changed from the first
  design, which left history and trash out). Deleting or overwriting a file therefore moves bytes into history: the room comes
  back when the trash is purged or the versions are pruned, not at the delete. The volume reserve (`ERI_FILES_RESERVE_MB`)
  still protects the disk.
* The check runs when an upload is opened (declared size, **reserved** against quota and free space together with the other
  open uploads, and capped per person and for the server), when each PATCH arrives, while a body of unknown length streams
  (it stops at the headroom that is left), and again inside the commit under the one writer lock, so N concurrent uploads
  cannot jointly exceed the quota: the sum stays at or below the limit and the rest are refused.
* The refusal is **507 Insufficient Storage** over the native API and WebDAV, nothing is written, and the JSON body is
  `{"error":{"code":"quota","message":...,"used_bytes":U,"quota_bytes":Q,"incoming_bytes":N}}` (`no_space` for the volume).
* A replacement counts the file it replaces as freed. A **trash restore** only moves bytes from the trash to the live tree, both
  counted, so it never answers 507 on quota.

### 992.16 Advisory locks

`file_lock(id, space, item, owner, token, ts, expires)` (migration v4). `POST /v1/files/{space}/locks {"item","ttl_s"}`
takes a lock (TTL 1 minute to 24 hours, default 1 hour), `PUT .../locks/{token}` refreshes it, `DELETE .../locks/{token}`
releases it, `GET .../locks?item=` lists the live ones. A second person's request for a locked item answers 409
`locked` with the holder's name and expiry; the same holder re-locking refreshes.

**A lock never blocks a commit.** Writes, moves and deletes ignore it; when the writer is not the holder and a live lock
exists, `item_get` carries `locked_by` so a client can show it, and a sync client that wrote anyway
produces the usual conflict copy through the revision check, not through the lock (the journal does not record locks). Expired locks are removed lazily by the next query. Locks need write access to the space.

### 992.17 Not done (and why)

* WebDAV `LOCK`/`UNLOCK` still use the in-memory `MemLs` of each DAV handler: they are lost on restart and are not
  the same lock as 992.16. Bridging them needs a vendored `dav-server` change; Office and Finder keep working as before.
* Per-folder exceptions inside a space, public links with "drop", notifications (ntfy), selective sync, trash and versions
  UI, alarms: later in F4 and not part of this change.
* The Second Brain does not yet call `auth/invalidate` when it revokes a token (and the hook needs an `all` token: see 992.14).
* Nothing is deployed; the helper has no Dockerfile or compose entry (a new image would be a separate, reviewed change).
