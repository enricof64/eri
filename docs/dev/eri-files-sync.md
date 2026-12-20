# ERI Files sync (F2, the part that runs without a Mac)

`eri-sync` keeps **one folder** in step with a space of `eri-files-server`. This page is the contract of the engine, how it
is tested (a seeded simulation, a million scenarios), what it found in the server, what is still open, and the list of what
only a Mac can finish.

Crates (`rust/crates/`):

| Crate | What it is |
|---|---|
| `eri-sync-core` | the **pure planner** (`plan.rs`), the **engine** (`engine.rs`: one round over three seams), the seams (`transport.rs`: `Transport` = the server, `LocalFs` = the folder; `state.rs`: `StateStore` = the client database) and the **simulation** (`sim/`: model server, in-memory folder with faults, scenario driver, invariants). std + serde + blake3 + unicode-normalization only, no async runtime |
| `eri-sync-fs` | the real seams: `DirFs` (a directory), `SqliteState` (the database), `HttpTransport` (the `/v1/files` API, std TCP) and the `eri-sync` command |

## The model in one page

* One authority: the server. Items have an id (`Rid`) and two revisions: `content_rev` (bytes) and `place_rev` (name or
  folder). An edit on one side and a rename on the other are **not** a conflict.
* Three trees: **local** (a scan), **remote** (the journal applied: a journal row only says "item X changed", the client
  `stat`s X, so applying a change is idempotent and the snapshot/journal boundary is "read the head, list, replay from the
  head"), **base** (what both sides agreed on, persisted).
* `plan(local, state, cfg) -> ops` is a pure function. The engine keeps **no queue**: every round starts from the persisted
  state and a fresh scan, so a crash at any point leaves a state the next round understands. Operations carry a UUID
  (stored before the request is sent); the server returns the stored result for a retry.
* Writes are conditional (`If-Match` etag, `base_place_rev`, `base_content_rev`, `base_dir_rev`). A 412/409 means the world
  changed: re-plan.
* Conflicts: the server keeps the name; the local bytes become `name (conflict <device> <date>).ext` and are uploaded as a
  new file. Same bytes on both sides: nothing to do. **Edit beats delete.** Delete vs rename: the delete stands (the bytes
  are in a trash on both sides). Two moves of one item: the server's place wins.
* Names are **never rewritten** (except the conflict suffix). NFC vs NFD is not a rename; a difference in case is. Two
  local names with one `name_key` (Linux) are `Blocked(name_collision)`, never two uploads; on a case-folding volume a
  server name that collides is not downloaded (`hidden_to_ci_client`).
* Directory moves are one operation (children follow by identity: inode, else expected path). A rename **cycle** (a<->b) is
  one `Chain` that goes through a transient `.eri-swap-*` name; a crash in the middle is finished by the planner (that
  name means "unsettled").
* A recursive delete of a folder carries `base_dir_rev` and is planned only when everything below is known and unchanged.
  The engine reads the folder's current revision first (the journal does not name ancestors).
* **410 / epoch change / lost database -> resync.** Ids are not trusted; the old base becomes *hints* (path -> hash).
  A local file the server lacks is **uploaded only with evidence that it is new** (no hint, or edited since); a known and
  unchanged one is **quarantined** (reported, never uploaded, never deleted). With no history at all (database lost)
  everything local-only is quarantined unless the folder was set up with `--adopt`. A resync never deletes on either side
  from absence; `eri-sync release PATH` lets a person decide.
* Guards: the `.eri-root` sentinel must exist (unmounted or emptied folder = nothing happens); more than 20% **and** more
  than 50 files deleted in one pass stops and asks (`--confirm-mass-delete`); a file still being written (mtime newer than
  2 s) is not read yet; a share revoked mid-way ends the sync and deletes nothing.

## Running the tests

```
# in the dev image, as for every Rust job (agent-rules.md): flock, nice, own target dir
cargo test -p eri-sync-core -p eri-sync-fs            # ~1 min: 20,000 model scenarios, 150 against the real store,
                                                       # 26,820 crash points, 300 differential seeds, the CLI chaos tests (about a minute with `ERI_FILES_TEST_TMP` on tmpfs, several on a plain disk: set it to `/dev/shm`)
# the default suite is sized for a runner whose temp dir is a plain disk (every commit of the real store fsyncs: the
# differential test with 3,000 seeds took 6 minutes there); point ERI_FILES_TEST_TMP at tmpfs for the long runs
# the million:
ERI_SIM_SEEDS=1000000 cargo test --release -p eri-sync-core --test sim_model million -- --ignored --nocapture   # ~35 s
ERI_SIM_STRICT=1 ...                                  # do not skip the known-failing seeds
# a failing seed prints SIM_SEED=n and the command; replay it with a full trace:
ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_model replay -- --nocapture
ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_real  replay_real -- --nocapture
ERI_SIM_CRASH=6:7 ERI_SIM_SEED=0 ...                  # kill the client at checkpoint 7 of its 6th round
ERI_DIFF_SEEDS=20000 cargo test --release -p eri-sync-core --test differential
ERI_SIM_REAL_SEEDS=20000 cargo test --release -p eri-sync-core --test sim_real
```

The CLI tests start the real `eri-files` binary: `cargo build -p eri-files-server` first (or `ERI_FILES_BIN`). A missing
binary **fails** the tests.

### What the simulation is

`sim/` drives the REAL planner and engine with 2-3 clients and a server through a seeded script (splitmix64, no `rand`):
user edits (in place and safe-save), creates, deletes, renames and folder moves, other writers (WebDAV-style puts and
deletes), journal compaction, index rebuilds with new ids, client database loss, revoked shares, a vanished folder, a full
disk, files still open. Faults: request lost, **response lost after the server applied it** (retried with the same
operation id), duplicate delivery, a transfer cut half-way, and the client **killed at any of ~10 checkpoints** per round.
Then a fault-free healing phase and the invariants of the plan (section 14):

| | Invariant | Checked as |
|---|---|---|
| I1 | no loss | every content created and not destroyed by its own owner is still somewhere (a folder, a sync trash, the server tree, its versions, its trash) |
| I2 | convergence | after healing every folder equals the server tree, modulo quarantined/blocked paths |
| I3 | no duplicates, no ghosts, no cycles | the server tree (unique name keys, live parents), the client's view of it, no base entry without an item |
| I4 | idempotent retries | a duplicate delivery does not write the journal and answers the same |
| I5 | no spurious conflict | an edit on one side and a rename/folder move on the other leave no conflict copy |
| I6 | crash recovery | `crash_at_every_checkpoint`: kill at every checkpoint of the first six rounds, same invariants |
| I7 | no resurrection | content deleted on the server (by anybody) does not come back; journal without gaps |

Three suites share the driver: `sim_model` (the in-memory **model server**, fast: 1,000,000 scenarios in ~35 s on 8 threads),
`sim_real` (the same scenarios against the real `Store`: every commit fsyncs, so 150 by default, 20,000 in a long run) and
`differential` (random raw operations, right and wrong revisions, replayed and reused operation ids, case/NFC collisions
sent to the model **and** the store: the same kind of answer to every mutation and the same tree after it; 300 seeds by default, 20,000 in a long run). The differential test is what lets the
million model runs stand for the server. Crashes *inside* the server's commit are covered by its own `crash_tests.rs` and
`bins/eri-files-server/tests/chaos.rs` (`kill -9` of the real binary), which the CLI tests repeat from the client side.

### Result (2026-12-20, release, 1,000,000 seeds from 0, `ERI_SIM_STRICT=1`)

15,171,434 rounds, 15,572,195 operations, 111,582 injected client crashes, 3,280,467 resyncs, 572,188 quarantined files.
**997,684 scenarios pass; 2,316 (0.23%) do not, so the command still does not exit 0.** Violation lines over every failing
seed: I1 (data loss) 0, I4 (idempotency) 0, I5 (spurious conflict) 0 in the random scenarios; I2 1,592, I3 994, I7 511,
no convergence 41. The crash sweep has 4 failing points of 26,820. Against the real store (150 seeds): 2 fail.

What changed since 1.12% (the oracle is as strict as before or stricter):
* **The client now asks the server what it deleted** (`Transport::deleted_evidence`, the server's EXISTING
  `POST /reconcile` and `Store::reconcile`): a local file whose bytes the server holds in its trash or replaced versions is
  quarantined (`deleted_on_server`), never uploaded as new. In a resync the old base also works as evidence by CONTENT,
  not only by path, so a file renamed while the client was away is recognised. I7: 7,626 -> 511 lines.
* Progress bound: five identical plans with nothing achieved = `stuck`, reported (no-convergence 1,469 -> 41).
* I2 oracle: an item the client followed by file id into a blocked or quarantined path is parked, not missing.

### Class table (first violated invariant x what the trace had; 1,000,000 strict)

| Class | Seeds | Verdict after reading traces |
|---|---|---|
| I2, epoch change (rebuild/compaction), no quarantine | 563 | planner: a resync adopts by path; a folder moved by the server while the client had it open is not followed |
| I2, no epoch change, no quarantine | 481 | planner: tangled folder/name cases (a folder where a file is, a name taken on a case-folding volume, moves into each other) |
| I2 with database loss and quarantine | 169 + 105 | by design for the quarantined part (reported, waits for `eri-sync release`); the rest as above |
| I7, epoch change | 206 + 78 + 68 | planner: the instance is not in the old base nor in the server's trash (a copy made while offline); needs instance ids on the server |
| I3 (stale client view, ghost base entries) | 994 | planner: a journal row for a folder that reappears does not carry its children; a base entry survives a folder moved into a blocked path |
| no convergence | 41 | reported as `stuck`, not retried |
| crash I5/I3 | 4 | crash between a local rename and the base update of a safe-saved file |

I7 lost-acknowledgement case, read from seeds 290/453 (an upload is applied, its response is lost, the person renames the
file, another writer deletes the item): the client holds no record of the item, and **the server has no read-only "was this
operation applied?" call**. A replay with the same operation id is only a read when the request is identical, and after a
rename it is not (the path is part of the fingerprint), so replaying would create the file at the old name. The exact
server change that closes this class (NOT made here, server crates are off limits): `GET /v1/files/{space}/ops/{op_id}`
returning the stored result (`item`, `content_rev`, `place_rev`, `deleted`) or 404, kept as long as `op_result` rows are
(`purge_op_results`). The client then asks for every persisted op id of an upload it could not finish, binds the item if it
exists, and treats `deleted: true` as a tombstone. Until then these seeds stay in `known_failing_seeds.txt`.

The reduced strict CI run is NOT in place and the skip lists are not empty (54, 2 and 4 entries): each listed seed is one of
the classes above and none is one of the five server defects below, so they cannot be justified by them yet.
Reading the check: I2 compares every folder with the server tree, leaving out only the paths the client itself reports as
quarantined or blocked. I7 is a heuristic on content hashes (every scenario writes unique bytes): it exempts a content a
person has ever *moved by hand* (a client without file ids sees a rename as delete + create), which weakens it for those
bytes; the deletions it counts are the ones that reached the server (by the other writers or by a client's delete).

## What the simulation found in the server (not fixed here: other agents own that crate)

1. **Trash slot collision (ENOTDIR).** A file and then a folder of the same name deleted within one second: `trash_target`
   chooses the slot `<stamp>` because `<stamp>/<name>/<child>` "does not exist" (a file is in the way), then
   `create_dir_all` fails with ENOTDIR and the delete fails with a 500 (`Other("io: Not a directory")`). Repro:
   `put é`, `delete é`, `mkdir é`, `mkdir é/c.txt`, `delete é/c.txt` (differential seed 6). Fix: also treat a slot whose
   prefix is a file as taken (or add the counter to the slot on any failure).
2. **`next_seq` restarts at 1 after the journal is emptied.** `compact_journal` deletes every row older than the cutoff;
   when that is all of them, `next_seq = MAX(seq)+1` gives 1, below `journal_floor`, and `head` (also `MAX(seq)`) is below
   the floor: every client (new ones included) gets 410 forever. Fix: `next_seq = MAX(MAX(seq), journal_floor)+1` and
   `head` the same. (`sim_real` expires cursors with `rebuild` instead, so it can run.)
3. **Paths address items by exact spelling, uniqueness is by key.** `lookup` of `A` when the item is `a` is "not found" (and
   `put a` over `A` is `name_exists`). Correct, and now documented and tested (differential); the client therefore always
   addresses items by their server spelling. Noted because a WebDAV client that is lenient here will diverge.
4. **The ops API addresses items by path, not by id.** A move or delete sent for `p` acts on whatever is at `p` now; the
   base revision is the only guard and two items can share a `place_rev`. The client sends the etag/revisions it saw, and the
   planner defers anything that overlaps a pending move, but an `item`/`id` precondition in `/ops` would close the window
   (harmless for data, it can only misplace).
5. **A journal row does not name the ancestors of the item**, so a folder's `dir_rev` is not observable from `changes`.
   The client reads it with a `stat` before a recursive delete. Cheap on the server side to add: journal the ancestors, or
   return `dir_rev` changes in `changes`.

## Open (what the simulation still fails, ranked)

1. **I7 after a resync with no usable history** (0.34%): a client whose database was lost, or whose cursor expired and whose
   old path hints no longer match (the file was moved on the server meanwhile), cannot tell "deleted on purpose" from "never
   downloaded"; the safe side is to keep the bytes, and when the name is taken they become a conflict copy that is uploaded.
   A stricter rule (quarantine the copy too) trades this for a folder that does not converge. Needs a product decision,
   probably "quarantine copies whose bytes the server's trash/versions already hold". The evidence exists: the server's
   `POST /{space}/reconcile` (and `Store::reconcile`) classifies local files as deleted-on-server / ambiguous / new; **the
   client does not call it yet** (a `Transport::reconcile`, a `Resync` field and one planner rule), and this is the first
   thing to do to shrink I7.
2. **Non-convergence and I2/I3 in tangled folder/name cases** (0.36%): two clients moving subtrees into each other while a third renames
   an ancestor, a quarantined or blocked folder under a moved parent, a local file where the server has a folder. Every one
   is a loop of "operation refused, re-plan", never a loss. A per-operation give-up counter that turns a stuck item into
   `Blocked(reason)` and a report is the planned answer.
3. **I3 stale client view** (0.1%): a journal row for a folder restored from the trash does not carry its children (the
   client lists a folder that appears, but not one that reappears under a known id).
4. The default run skips the seeds in `tests/known_failing_seeds*.txt` and `known_failing_crash.txt` (10 of 26,820 crash
   points, all I5/I3 after a crash between a local rename and the base update of a safe-saved file).

## Not done in this phase

* The Tauri/`eri-desktop` UI, UniFFI/Swift/Kotlin, File Provider (F5) and the migration (F3), as agreed.
* Resumable chunked uploads (`/uploads` + `PATCH`): the client uses `PUT /content`, which the server stages and commits
  atomically; a cut upload restarts. The state machine has no `Uploading(offset)` yet.
* TLS (`https://`): the client speaks plain HTTP like `eri_files_core::httpc`; see the Mac checklist.
* A real full-disk test (`mount -t tmpfs -o size=64k`) needs CAP_SYS_ADMIN; the dev container has none. `tests/dirfs.rs`
  injects ENOSPC and the simulation fills the disk; the tmpfs test is item 9 of the Mac checklist (it also runs on any
  Linux box with root).
* The model's folder revision (`dir_rev`) is not the store's (see the differential test): a correct recursive-delete guard is
  exercised against the real store (`sim_real`, the CLI mass-delete test), not by the differential test.
* Clock skew and sleep are not simulated: the engine never compares clocks for correctness (revisions and hashes decide);
  the only clocks are "settled for 2 s" and the stamp in a conflict name.

## The Mac checklist (what needs the owner's Mac, in order)

`DirFs` uses only POSIX calls (`std::os::unix`), so it should build on macOS, but that was **not** checked here (no Darwin target in the dev image): item 1 is the first thing to do. What follows is behaviour only a real Mac shows.

1. **Build and run the Linux suites on the Mac** (`cargo test -p eri-sync-core -p eri-sync-fs`): the CLI tests start the
   server binary, so build `eri-files-server` for `aarch64-apple-darwin` first. Expect failures only in the items below.
2. **APFS case-insensitivity** (`case_insensitive: true` is the default on macOS in `eri-sync init`): `a.txt` -> `A.txt` is
   a rename of the same inode (`DirFs::rename` allows it by comparing dev/ino); two server names with one key must show up
   as `hidden_to_ci_client` and not be downloaded. Check with `Report.pdf` / `report.pdf` created on the server by WebDAV.
3. **NFC/NFD**: APFS keeps the bytes of a name, HFS+ normalises; Finder and Safari hand back NFD. Create `é` both ways in
   Finder and from the shell; the planner treats them as one name (`same_name`), the server keys on NFC. Confirm no
   upload/delete loop.
4. **File ids**: `st_ino` on APFS is stable across renames and **reused after delete**; confirm a delete-then-create does not
   make the planner see a move+edit (it is safe, but check the op log).
5. **FSEvents** as an accelerator only: wake `once` when a scan is due; the periodic scan stays the truth (do not add the
   `notify` crate; a 20-line `FSEventStreamCreate` binding behind `cfg(target_os = "macos")` is enough).
6. **Packages and bundles** (`.app`, `.pages`, `.numbers`, `.key`, `.photoslibrary`): they are folders that apps rewrite
   non-atomically and in place. Decide: sync them as opaque units (scan a package as one entry whose hash is the tree hash,
   upload on quiet) or exclude them. Not decided; the engine currently treats them as ordinary folders.
7. **Extended attributes and resource forks** (`com.apple.quarantine`, Finder tags, `com.apple.ResourceFork`): not synced.
   Decide whether Finder tags travel (server side `xattr` is a hint only, plan 5.1); `._*` AppleDouble files appear on non-APFS
   volumes and must be ignored.
8. **Names macOS cannot hold** (`:` shows as `/` in Finder, reserved names): `PlanCfg::strict_names` is on for macOS and
   marks them `Blocked(invalid_name)`; confirm the report reads well.
9. **A full disk**: `hdiutil create -size 2m -fs APFS -volname full ...` and sync a bigger file into it; expect `disk_full`,
   no `.eri-part` left, local files intact (the Linux twin is `mount -t tmpfs -o size=64k`).
10. **Sleep and wake**, VPN changes, Wi-Fi roaming: run `eri-sync watch --interval 10`, close the lid mid-upload, reopen:
    the retry must reuse the operation id (`state.sqlite`, table `kv`, kind `opid`) and end quiet with nothing doubled.
11. **Gatekeeper / notarisation / launchd**: signing the binary, a LaunchAgent plist, Keychain for the device token (today
    the token sits in `.eri-sync/config.json`, mode 0600).
12. **TLS**: `https://` (rustls or `NSURLSession` behind the same `Transport` trait); the server sits behind Caddy.
13. **Time Machine / iCloud Drive / Spotlight**: exclude `.eri-sync/` from Spotlight (`.metadata_never_index`), decide about
    Time Machine; do not put the synced folder inside iCloud Drive.
14. **Five days of real use** (plan F2 (g)) on one real folder, then decide 10,000-file timings (plan F2 (d)): a first scan
    hashes every file once; the cache (`path, size, mtime, inode`) makes the next scans read nothing.
