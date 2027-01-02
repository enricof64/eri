# ERI Files sync (F2, the part that runs without a Mac)

`eri-sync` keeps **one folder** in step with a space of `eri-files-server`. This page is the contract of the engine, how it
is tested (a seeded simulation, a million scenarios), what it found in the server, what is still open, and the list of what
only a Mac can finish.

Crates (`rust/crates/`):

| Crate | What it is |
|---|---|
| `eri-sync-core` | the **pure planner** (`plan.rs`), the **engine** (`engine.rs`: one round over three seams), the seams (`transport.rs`: `Transport` = the server, `LocalFs` = the folder; `state.rs`: `StateStore` = the client database) and the **simulation** (`sim/`: model server, in-memory folder with faults, scenario driver, invariants). std + serde + blake3 + unicode-normalization only, no async runtime |
| `eri-sync-watch` | a wake-up from the system's file events (FSEvents on macOS; `Err` elsewhere, so the caller polls). The only crate of the sync client with `unsafe` |
| `eri-sync-fs` | the real seams: `DirFs` (a directory), `SqliteState` (the database), `HttpTransport` (the `/v1/files` API, std TCP) and the `eri-sync` command |

## Invariants (the contract every change is judged against)

These five hold for the engine and are what the simulation's oracle checks. A change that needs one of them weakened is a
design change and goes through the review, not through a skip list.

1. **Identity.** An item is `(space, epoch, item-id)`. A path *locates* an item, a hash *identifies bytes*; neither is the
   item. A binding (base entry: item id <-> local identity such as the inode) is kept through a rename, a move and a
   recovery inside one epoch. Evidence from another epoch (index rebuilt, ids reissued) is downgraded to a *hint*, and a
   hint never silently becomes a binding: a folder or file that happens to stand at the same path is not thereby the same
   item. Where identity is unknown the engine takes the safe side (keep the bytes, report) and says which path it is.
2. **Deletion suppression.** A deletion on purpose kills one *instance* (a lineage of an item), not a byte pattern. Stale
   propagation of that instance (an old copy re-uploaded by a client that missed the delete, a resync that finds the bytes
   "new") must not bring it back. What may legitimately carry the same bytes: a rename target (the person re-asserted the
   item), a conflict copy of a live edit, a new item the person created on purpose. Edit beats delete; delete beats a
   rename (the bytes are in the trash). Where the engine cannot tell, it quarantines and reports; it never uploads on a guess.
   **Refinement (2027-01-01):** a deletion this client *inferred from absence* (its own `DeleteRemote`: the file was no
   longer seen here) does not suppress the same bytes when they stand in this client's folder again. The folder itself then
   proves the inference wrong (a move it could not follow, a folder renamed under it, a file read at the wrong moment), so
   those bytes are uploaded again instead of being held as `deleted_on_server`. Deletions observed from elsewhere (the
   journal, another client, another writer) suppress as before. See "Phantom deletes" below.
3. **Durable unknown outcomes.** A mutation whose answer was lost (timeout, kill, response dropped) is an *unknown outcome*,
   not a failure and not a success. Its request, its operation id (UUID), the local identity and hash it was made from and
   its send state are persisted *before* the request leaves, survive renames, restarts and resyncs, and are removed only
   by an answer (the stored result of a retry, or the server's op lookup, spec 0994). Becoming quiet, timing out or
   resyncing never erases one.
4. **Base = verified agreement.** The base tree holds only what both sides were seen to agree on, written in one atomic
   delta together with the remote cursor that was fully processed. A remote view and its cursor advance together, after the
   whole batch is applied; a half-applied batch is replayed (applying a change is idempotent: the client `stat`s the item).
5. **Quiescence convergence.** Without new edits and with working I/O (a fault-free quiet tail: several passes in a row that
   do nothing while the server journal does not move) every folder equals the server tree. The only exemptions are paths
   the client reports by name with a reason it can justify (`name_collision`, `invalid_name`, `hidden_to_ci_client`, a
   quarantined file waiting for `eri-sync release`); once released and healed, they converge too. "Stuck" is a failure and
   must name real paths, never a pseudo-path.

How the oracle enforces them: identity -> I3 (no ghosts, no duplicates, no cycles) and I5 (no spurious conflict);
deletion suppression -> I7; durable unknown outcomes -> I4 (idempotent retries), I6 (crash recovery) and the lost-ack
tag of I7; base = verified agreement -> I3 (ghost base entries, the client's view = the server tree); quiescence
convergence -> I2 (and "no convergence"). I1 (no loss) guards all of them.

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
  from absence **without a person**: a server file the old base knew at that path with those bytes and that is now missing
  here is taken for a deletion, but every such deletion is held by the mass-delete guard (reason `resync`, whatever the
  count) and the resync does not finish until a person confirms or restores the set; `eri-sync release PATH` lets a person
  decide about a quarantined file.
* Guards: the `.eri-root` sentinel must exist (unmounted or emptied folder = nothing happens); the **mass-delete guard**
  (below) holds a large set of deletions for a person; a file still being written is not read yet
  (its mtime must be older than 10 s *and* its size, mtime and inode the same as the last scan saw them, in this process or an
  earlier one: `.eri-sync/seen.json`; a file the engine installed itself counts as settled); a share revoked mid-way ends the
  sync and deletes nothing.
* **Mass-delete guard** (`eri_sync_core::plan::guard`). The deletions of a round are counted on both sides together (files
  that would be deleted on the server because they are gone here, and files that would go to the sync trash here because the
  server deleted them; a folder counts every file below it; an item that only *left* the folder does not count). The round
  is held when it deletes **more than 10 files and more than 20%** of the files the folder knows, **or more than 200 files**
  whatever the share (a folder of 10,000 does not lose 2,000 in one go). This does not depend on any history, so it holds on
  the very first round too. A slow trickle is held the same way: what this client deleted without a confirmation in the last
  24 hours (`deleted_log`) counts with the round's, against the same floor, share and cap. Every deletion a resync would make
  from absence is held, whatever the count. The floor is strict: 10 files out of 10 go through.
  When it trips, **the whole set is held** (none of it is applied; the rest of the plan goes on), the pass ends with state
  `needs_confirmation`, `reason: "mass_delete_held"`, and `mass_delete` in `status.json` describes the set (see the Mac client
  contract). Its `digest` (16 hex digits, BLAKE3 of a canonical text of the set: side, item id, path, revisions, kind, files
  per deletion) is what a person answers for, once, with `eri-sync once`:
  * `--confirm-mass-delete=<digest>`: apply exactly that set. Confirmed deletions are the person's: they are not logged in the
    24-hour window.
  * `--restore-mass-delete=<digest>`: undo it. A file gone here is downloaded again (a folder with everything below it);
    a file the server deleted is uploaded again as a new file (its old item stays in the server's trash). Restore is a
    person's explicit undo, so it runs whatever the folder's direction would do on its own (an upload-only mirror gets its
    files back; a download-only copy sends its files back), and it never overwrites: a download lands only on a free name.
  An answer applies only when the set planned now is exactly the one named (later rounds of the same pass may finish a part
  of it). If the set changed in the meantime (one more file deleted, one file back), nothing is deleted or restored, the
  command exits with **8** and `status.json` holds the new set and digest. A bare `--confirm-mass-delete` (no digest) is
  refused, and `watch` takes no answer: a blind yes would also cover whatever the set grows into. The library (Android)
  takes the same answers as `confirm_mass_delete_digest` / `restore_mass_delete_digest` (`eri_sync.h`); its old boolean
  `confirm_mass_delete` is still parsed and confirms nothing.
  Not covered yet: a burst of *modifications* (every file of the folder rewritten in minutes, as an encrypting malware does)
  is uploaded as edits; the server's versions keep the previous bytes, but there is no pause and no "restore the folder as
  of a date". That guard needs a signal that tells a malicious rewrite from a legitimate one (a checkout, an export) and a
  server-side restore; it is left for a later step rather than guessed here.
* **What the scan cannot read is reported, never left out.** An entry the scan sees but cannot read is an unreadable entry with
  its reason: `permission` (mode, access list, a privacy setting), `io` (a disk or a share that answers with an error, a listing
  cut short), `dataless` (a cloud placeholder, never opened), `symlink`, `special` (pipe, socket, device), `not_utf8` (reported
  under its lossy spelling). It holds its name, and nothing is deleted, uploaded, downloaded, moved or forgotten at it or below it,
  on either side, in the normal plan and in a resync; it is reported as `blocked: unreadable: <why>`. The base keeps what it knew,
  so when the entry can be read again the ordinary rules apply: no quarantine, no release. While a `permission`, `io` or
  `dataless` entry lasts the folder is not in step (`waiting`, exit 2); a link, a special file or such a name stays reported
  and the folder can be `idle`.
* **Volumes mounted inside the folder are never synced into.** A folder on another device than the synced folder is
  `unreadable: mount`, and the scan remembers it (`mounts.json` in the state folder). When the volume goes away the placeholder
  folder stays held, empty or not (a `.DS_Store` or a note written into it is not the volume's content), and so does a
  placeholder that is removed, until a person runs `eri-sync release-mount --dir D <folder> --confirm-delete`; from then on
  what is missing in it is an ordinary deletion, so the files the server holds under it and the folder does not are deleted
  on the server (into its trash). Without `--confirm-delete` the command only says how many files that would be and changes
  nothing; on a folder where a volume is mounted right now it says `still mounted: nothing changed`. This is a separate
  command on purpose: `release` is for quarantined files and means "upload it". The first list of mount points (a JSON array
  of paths) is still read, and rewritten in the current form. The first scan over a state left by a client that did not know mount points also holds a folder found
  emptied of every file that client saw in it (`unreadable: suspect_empty`, not in step) until a person releases it the same
  way (`release-mount`) or one of those files is back. A folder emptied under this client is an ordinary deletion.
* **Deleted elsewhere while unreadable here.** If another device deletes a file while this folder cannot read it, the
  deletion is applied here once the entry is readable again, or the file is held in quarantine as `deleted_on_server`. Both
  are the prudent outcome: the file is never uploaded again silently.
* A file a person released (`eri-sync release`) is not listed under `quarantined` in `status.json` any more: it is uploaded
  by the next pass.
* **Links are never followed below the folder.** Every path is opened one component at a time from the folder with
  `O_NOFOLLOW` (`openat`), and every write (a folder made, a staged download and its install, a rename, the trash) goes
  through the descriptor of its parent folder, so a link that stands where a folder was never makes a write land outside. The
  folder itself may be reached through a link of its own.
* **Ignore rules** (`eri_sync_core::ignore`): globs over one name (`*`, `?`, case-insensitive; a pattern with a `/` is anchored at
  the folder's root). A match, or a folder above it that matches, is never uploaded, never downloaded, never deleted, never
  quarantined and never waited for (a stalled `.crdownload` does not keep the folder out of `idle`); it is listed but never read.
  An ignored name on the server is reported as `blocked: ignored`. `eri-sync-fs` applies `DEFAULT_IGNORE` unless the folder's
  configuration says otherwise (`init --ignore a,b`, `--ignore-add a,b`, `--no-ignore`); the core's default is no rule, so the
  simulation is unchanged. The engine's own names (`.eri-part`, the state folder, `.eri-swap-*`) are not in the list.
* **State outside the folder** (`--state-dir S` on every command). The database, status, lock, trash, uploads and observations
  live in `S`; the folder holds nothing of ours (no `.eri-root`, no `.eri-sync`; only a staged `name.eri-part` during a
  download). The folder is recognised by an identity record in `S` (`identity.json`: volume and inode): a deleted and
  recreated folder, or a card mounted under the same name, is `root_missing` (a guard against mount and replace mishaps: a file system may hand a folder made right after the deletion of another the same inode, which looks like the same folder) (exit 3, nothing deleted or uploaded) until a
  person runs `eri-sync rebind --dir D --state-dir S`. Rebind means "the folder as it is now is the truth": what is missing in it
  is then an ordinary local deletion. The trash is moved with a copy, a hash check and an unlink when `S` is on another volume.
  Without `--state-dir` the layout is exactly the old one (the Mac app reads `<folder>/.eri-sync/status.json`).
* **A folder inside a space** (`init --folder "Inbox/Downloads"`). The configuration keeps the folder's id (looked up by path at
  `init`) and its last known path; each session asks the server for the folder's current path (so a rename or a move of the folder
  is followed; offline the last path serves) and wraps the HTTP transport in `Rooted`. This is the owner's view (a token with the
  whole space). A person who sees only granted folders addresses everything by `root=<uid>` and has sealed cursors: not built
  here, see the open list in `eri-files-shared-folders.md`.
* **Direction** (`init --direction two-way|upload-only|upload-keep|download-only`, shown as `direction` in `status.json`). `upload-only` is a
  mirror (a Desktop folder): new files, edits, renames and deletions here go to the server; nothing the server holds is brought
  here and nothing here is changed or deleted because of the server. `upload-keep` (Downloads) is the same without the deletions: new
  files, edits and renames go up, **a file deleted here stays on the server** (the state keeps the item, so the same name written
  again is an edit). `eri-sync capabilities` prints what the build can do as one JSON object (`folder_root`, `state_dir`, `ignore_rules`,
  `direction`, `upload_keep`); the Mac shell never gives a Desktop or Downloads folder to an engine that does not say so. `download-only` is a read-only copy: server changes come
  down (deletions through the sync trash); nothing is sent, a local edit stays local and a file deleted here stays deleted
  here. The planner drops the operations the direction does not allow before the mass-delete guard, so the folder can still
  be `idle`. Assumption of the mirror: others do not edit the same names on the server (a clash is not resolved, it is left).
* **Left is not deleted.** A client may sync one folder of a space (`rooted::Rooted`: the folder is the session's root, mutation
  paths get the folder's path in front). When the journal names an item whose ancestry no longer reaches the folder but which
  still exists, the item **left**: it is removed from the remote view with a `Delta::Left` marker, its local copy goes to the sync
  trash (hash-checked, as for any server-side deletion) and it does **not** count toward the mass-delete guard; a real delete
  still does. A file edited here meanwhile is kept and uploaded again (edit beats delete). Through a folder-only token the server
  answers 404 for an item that left (the same as a deletion, on purpose): there the client cannot tell the two apart and the
  guard applies as before.

## Running the tests

```
# in the dev image, as for every Rust job (agent-rules.md): flock, nice, own target dir
cargo test -p eri-sync-core -p eri-sync-fs            # ~1 min: 20,000 model scenarios, 150 against the real store,
                                                       # 26,820 crash points, 300 differential seeds, the CLI chaos tests (about a minute with `ERI_FILES_TEST_TMP` on tmpfs, several on a plain disk: set it to `/dev/shm`)
# the default suite is sized for a runner whose temp dir is a plain disk (every commit of the real store fsyncs: the
# differential test with 3,000 seeds took 6 minutes there); point ERI_FILES_TEST_TMP at tmpfs for the long runs (it must have more free space than the server's reserve: on a 2 GB tmpfs the CLI tests get 507 `volume full`)
# the million:
ERI_SIM_SEEDS=1000000 cargo test --release -p eri-sync-core --test sim_model million -- --ignored --nocapture   # ~35 s
ERI_SIM_STRICT=1 ...                                  # do not skip the known-failing seeds
# a failing seed prints SIM_SEED=n and the command; replay it with a full trace:
ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_model replay -- --nocapture
ERI_SIM_SEED=123 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_real  replay_real -- --nocapture
ERI_SIM_CRASH=6:7 ERI_SIM_SEED=0 ...                  # kill the client at checkpoint 7 of its 6th round
ERI_DIFF_SEEDS=20000 cargo test --release -p eri-sync-core --test differential
ERI_SIM_REAL_SEEDS=20000 cargo test --release -p eri-sync-core --test sim_real
# I8, no phantom delete (the no-delete generator; a seed replays with replay_no_delete, a schedule with ERI_SIM_ND=1 replay_schedule)
ERI_SIM_ND_SEEDS=1000000 cargo test --release -p eri-sync-core --test sim_model no_phantom_delete -- --exact
ERI_SIM_SEED=342 ERI_SIM_TRACE=1 cargo test -p eri-sync-core --test sim_model replay_no_delete -- --nocapture
ERI_SIM_SEEDS=1,2,3 cargo test --release -p eri-sync-core --test phantom_delete shrink_no_delete -- --ignored --nocapture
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
| I8 | no phantom delete | a file nobody deleted (no person's delete or edit, no other writer's delete or overwrite) is never held as `deleted_on_server` (checked after every round) and, after healing, is in the server tree, not only in its trash or versions. Exact only under the no-delete generator (`Opts::no_delete`), where it runs in every scenario; elsewhere `ERI_SIM_I8=1` turns it on as a diagnostic |

The **no-delete generator** (`Opts::no_delete`, test `no_phantom_delete`) is the property test for I8: unique names, nobody
deletes anything (people create, edit, rename and move files and folders; other writers only create and move), folder
renames and moves race file creates, moves and renames inside them on another client, kills are more frequent, and a
person may act **during** a round (`Step::Race`: a rename just before the round's n-th call into the folder, so also
between a request and the record of its answer). Its folders follow the real settle rule (`MemFs::settle`: a file is read
as stable only when the previous scan saw it at the same path with the same identity, or the sync installed it), so a new
file is not uploaded on its first scan and a moved file waits one scan, as on a real folder. A failure names the request
that took the bytes out of the server's tree (`they left the server's tree by: client N delete PATH op=...`).

Three suites share the driver: `sim_model` (the in-memory **model server**, fast: 1,000,000 scenarios in ~35 s on 8 threads),
`sim_real` (the same scenarios against the real `Store`: every commit fsyncs, so 150 by default, 20,000 in a long run) and
`differential` (random raw operations, right and wrong revisions, replayed and reused operation ids, case/NFC collisions
sent to the model **and** the store: the same kind of answer to every mutation and the same tree after it; 300 seeds by default, 20,000 in a long run). The differential test is what lets the
million model runs stand for the server. Crashes *inside* the server's commit are covered by its own `crash_tests.rs` and
`bins/eri-files-server/tests/chaos.rs` (`kill -9` of the real binary), which the CLI tests repeat from the client side.

### Result of the first million (2026-12-20, old oracle; SUPERSEDED by "Failure clusters" below, kept as history)

15,186,153 rounds, 15,589,065 operations, 111,784 injected client crashes, 3,283,086 resyncs, 572,507 quarantined files.
**998,558 scenarios pass; 1,442 (0.144%) do not, so the command still does not exit 0.** By first violated invariant: I2 772,
I7 501, I3 168, no convergence 1. I1 (data loss), I4 and I5: 0 in the random scenarios. Of the I7, 90 have a trace with an
upload the server applied and whose response was lost (`lostack` tag): those are blocked on the server (below). The other
1,352 are planner defects that are still open. Crash sweep: 2 failing points of 26,820. Real store (150 seeds): 1.

This round fixed (each with a named test in `tests/regressions.rs`):
* **I3, a folder that comes back:** the journal names the folder, not what returned inside it; the client now lists a folder
  again whenever its subtree revision moved, and drops what it no longer lists (seed 459).
* **A retried operation can answer with the stored result of an item deleted since** (replay returns the item "whatever its
  state"): the client checks it is alive before binding anything to it (seed 1970); a `DeleteRemote` answered "not found" for
  an item that `stat` confirms gone is a success.
* A move that cannot land because a folder on its way is a FILE here is not planned; the name conflict is settled first.
* (earlier this round) `/reconcile` evidence, content-based resync evidence, the progress bound, the stricter oracle.

Classes, by tag over 1,000,000 seeds (first invariant, `lostack`): I2 754 + 18 with lost acks, I7 411 (+ 90 blocked on the
server), I3 164 + 4. Verdicts read from traces: the I2 bulk is planner (a resync that adopts by path rather than identity
when a folder was moved by the server while the client held it; tangled folder/name cases on a case-folding or
normalising volume; an item moved by the person into a folder that cannot exist here). They are NOT fixed yet. The
seeds below 20,000 are in `tests/known_failing_seeds.txt` (32 entries) and labelled OPEN PLANNER DEFECTS: each is a bug,
not a limit. The 4 seeds that are blocked on the server are in `tests/blocked_on_server_op_lookup.txt` with the reason.
`ERI_SIM_SKIP=blocked cargo test ... --test sim_model seeds` skips ONLY those four; it fails today because of the open
list, and becomes the CI strict run when that list is empty. The proposal for the endpoint is
`docs/brain-assist/spec/0994-eri-files-op-lookup-was-this-operation-applied.md`.

Reading the check: I2 compares every folder with the server tree, leaving out only the paths the client itself reports as
quarantined or blocked. I7 is a heuristic on content hashes (every scenario writes unique bytes): it exempts a content a
person has ever *moved by hand* (a client without file ids sees a rename as delete + create), which weakens it for those
bytes; the deletions it counts are the ones that reached the server (by the other writers or by a client's delete).

### Failure clusters (2026-12-20/21, 1,000,000 seeds, `ERI_SIM_STRICT=1`)

The oracle was made honest first: I7 follows instances (no permanent exemption for bytes a client without file ids moved),
names compare NFC with case preserved on case-sensitive volumes, the healing phase needs three quiet fault-free passes,
quarantined files are *released* as `eri-sync release` does (repeatedly: a released folder exposes children) and must then
converge, only `name_collision`, `invalid_name` and `hidden_to_ci_client` may stay out of agreement, and a stalled round is
a failure that names real paths. One accommodation is an exemption and is named here: for a client **without file ids** a
file sitting under a blocked (unsyncable) folder is "parked" when exactly one base file and one local file carry its bytes (the
planner's own rule), so the server's copy is not required to appear in the folder. **The count went up first, as expected:
5,881 of 1,000,000 (0.59%, was 1,442), then came down with the fixes below to 660 (0.066%).** I1, I4, I5 stay at zero; the crash sweep (26,820 points) is now clean and its
list is empty.

Every failing seed is replayed from its recorded schedule (`sim/schedule.rs`, no random stream) and reduced by delta
debugging (`sim/shrink.rs`) to a 1-minimal schedule that still violates the same invariant. Clusters are keyed by
(invariant, the set of step kinds left, whether a client without file ids / a case-folding client takes part). The tool:
`cargo test --release -p eri-sync-core --test sim_cluster cluster -- --ignored --nocapture` with `ERI_SIM_SEEDS`,
`ERI_CLUSTER_OUT=dir` (table + one minimal schedule per cluster) and `ERI_CLUSTER_DUMP=file`; `replay_schedule`
(`ERI_SCHED_FILE=...`) replays one with a trace. `replay_matches_live` proves a recorded schedule reproduces the live run.
Regression tests are the minimal schedules themselves (`tests/schedules/*.sched`, `tests/regressions.rs`), not seed numbers.

| Step | Failing of 1M | I2 | I3 | I7 | stuck | no conv. |
|---|---|---|---|---|---|---|
| old oracle | 1,442 | 772 | 168 | 501 | 0 (hidden) | 1 |
| honest oracle | 5,881 | 1,863 | 168 | 3,107 | 742 | 1 |
| harness: release until nothing is held | 4,093 | 71 | 168 | 3,111 | 742 | 1 |
| id-less client binds a renamed file by its bytes | 1,721 | 170 | 184 | 633 | 733 | 1 |
| resync leaves a late folder's name to the normal planner | 1,273 | 169 | 183 | 634 | 286 | 1 |
| NFC respelling is no move; a cycle with the server's tree yields; bytes of a gone item are asked about | 1,028 | 177 | 184 | 431 | 235 | 1 |
| oracle follows id-less parked items by bytes; rebind when the old name was reused | 933 | 92 | 186 | 416 | 238 | 1 |
| durable pending creates + op lookup (spec 0994) | 866 | 92 | 187 | 347 | 239 | 1 |
| a parked item deleted on the server leaves no ghost base entry | 678 | 92 | 0 | 347 | 238 | 1 |
| an unknown outcome holds the bytes back (`unknown_outcome`) | 660 | 92 | 0 | 329 | 238 | 1 |
| **round 2** operations that cannot settle become "not synced on this device"; an item steps aside for its own parent | 422 | 54+ | 0 | 329 | **0** | 1 |
| a resync follows a rename by content, keeps both when it cannot tell | 164 | 54 | 0 | 109 | 0 | 1 |
| a file put on a name is not an edit; adoption by content also when the server moved the item | 98 | 19 | 0 | 78 -> 55 | 0 | 1 |
| oracle: a twin that already stands is another instance (the deletion kills one) | 26 | 19 | 0 | 6 | 0 | 1 |
| pending operations cover updates; a retried result is bound only after a successful stat; the base is what the operation left | 7 | 6 | 0 | 0 | 0 | 1 |
| held-back edits stay held; a place under a blocked name is reported; the same place by name is no move | 2 | 2 | 0 | **0** | **0** | **0** |
| round 3: a differently-cased twin does not wait on another item's parked move (volumes that tell cases apart) | **0** | **0** | 0 | 0 | 0 | 0 |

Round 2 left the strict million at 2 failing seeds (522226, 931882: I2, both above 20,000); **round 3 closed both: 0 of 1,000,000 fail**; ends with parked operations:
181 clients in 129+ scenarios (about 0.013%), each one listed by path in every round. Oracle accommodations of this round, all
named: a blocked name hides its subtree in any Unicode form; an item parked under a blocked name takes its subtree with it,
and folders the client would only create for a parked operation are not expected; a deletion kills one instance (a twin with
the same bytes that already stands is another instance).

### Phantom deletes (2027-01-01)

A two-client run on a real folder (random creates, renames and moves, watches killed, the server restarted) ended, in a
few runs, with a file that nobody deleted missing from the server and held as `deleted_on_server` on one client, with
the state `idle`. The common element: a folder renamed on one client while the other created, moved or renamed a file in
it, with a process killed nearby. The old oracle could not see it: I1 counts the server's trash as "somewhere", I2 leaves
quarantined paths out, and releasing the quarantine made the folders converge.

With I8 and the no-delete generator, 421 of 20,000 scenarios failed (229 with a client without file ids, 192 with file ids
only). Three causes, each a deletion the client inferred wrongly, after which its own bytes read as "deleted on purpose":

1. **The identity of an upload or a folder create was read after the answer** (`engine.rs`, `Upload` and `Mkdir`: the
   inode came from a `stat` of the path once the server had answered). A person who renames or moves the entry while the
   request is in flight leaves nothing (or something else) at that path, so the base entry got no inode. The next round
   could not find the item (no inode, not at its path) and read it as deleted here: `DeleteRemote`. The renamed file was
   then new, its bytes were in the server's trash, and it was quarantined. Minimal counterexample (four steps,
   `tests/schedules/renamed_while_its_upload_is_in_flight.sched`): create `n20.txt`; one round (not settled yet); the
   person renames it to `m30.txt` at the third folder call of the next round, the one that uploads it. **Fix:** the
   identity is read before the request (the inode of the bytes that are sent); an entry that is gone before the request
   is re-planned.
2. **A folder missing here was deleted recursively while one of its items still stood here elsewhere** (`plan.rs`,
   `local_missing`). A client without file ids sees a folder rename as "old folder gone, new folder"; it follows the files
   by their bytes, but deleted the old folder, with the files the server still held in it, before their moves. The same
   happens with file ids when a file is moved out of a folder and the folder is then removed. **Fix:** where the folder
   would go in one recursive delete (everything below known and unmoved on the server) and an item below it is bound to
   an entry this folder still holds elsewhere, the folder is not deleted yet: the item's move goes up first (the folder
   waits a round); an item held back here for good (an ignored or invalid name) keeps the folder on the server, reported
   as `not_synced_here`. An item the server moved, or one standing on the engine's own transient swap name, goes back to
   its place on the server as before (the folder is then made again, or deleted as before).
3. **A base entry without a recorded inode** (the bug above wrote such entries, and databases that exist today hold them)
   could not follow a rename on a volume with file ids. **Fix:** such an entry follows its bytes to an unbound local file
   whose inode no other base entry claims, as on a client without file ids (exactly one candidate on each side).

The net under all three (invariant 2, refinement): every `DeleteRemote` records the bytes it takes off the server in the
client's state (`State::self_deleted`, SQLite kind `selfdel`), written **before** the request so that a lost answer or a
kill after the server applied it is covered; bounded to 20,000 entries; an entry goes when the bytes are uploaded again.
The server's deletion evidence for those bytes does not quarantine them in this folder: in doubt they are uploaded again.
A known edge of the net: if this client's wrong deletion and another person's real deletion of the same file cross, the
file comes back (the other deletion found it already gone). Nothing is lost; the person deletes it again.

Tests: `tests/phantom_delete.rs` (the two traces as sweeps with a kill at every checkpoint of the rounds around the race,
with and without the file uploaded first; racing versions where the move lands at each folder call of the uploading
round; the shrunk schedule), `sim_model` `no_phantom_delete` (20,000 seeds; `ERI_SIM_ND_SEEDS=1000000` for the long run)
and `no_phantom_delete_at_every_checkpoint` (a kill at every checkpoint of the first 12 rounds), planner unit tests in
`plan.rs`, and the `selfdel` round trip in `sqlite.rs`. Before the fix the racing sweeps fail and the property fails in
about 2% of seeds. After it: I8 holds in 1,000,000 no-delete scenarios (0 failures) and in the crash sweep (100 seeds, a kill
at every checkpoint of the first 12 rounds), and the default strict million still passes (0 of 1,000,000).

**Open (found by the same generator, not a deletion):** 13 of 1,000,000 no-delete scenarios end with a client that reports
quiet while its view of the server tree misses one item the server still holds (I2/I3; seeds 65345, 122405, 161521,
169190, 285049, 452845, 452873, 489590, 577781, 607433, 726299, 759356, 807656, all above the 20,000 of the default run). In
these traces the other client moved a folder. The same seeds fail the same way on the code before this change (169190
failed I8 first). In the one trace read (122405) the client's view drops the item, the client forgets its base entry and
uploads the renamed file again as a new one, so the server holds both. The cause is not traced yet. `ERI_SIM_I8=1` on the
default generator (which deletes on purpose, so its ledger cannot be complete) reports 55 of 20,000 seeds (27 with a client
without file ids): a diagnostic only, not a gate.

Not reproduced in the simulation: the **server restart** of the real run (the model has no restart and no server-side
scan of its tree). A server scan that marks an item as vanished while a client moves it would also produce
`deleted_on_server` on that client, and the net above does not cover it (it covers only this client's own deletions).
`MkdirLocal` still reads the inode of the folder it just made after making it (a person renaming it in that instant gives
a base entry without an inode; with fixes 2 and 3 the worst case is a folder made again, not a deletion).

## Inode reuse: an inode number is a hint, not an identity (M1)

A file system hands a freed inode number out again at once (ext4, f2fs). Binding a local entry to a base entry by number alone
took a NEW file for the old item renamed and rewritten: `MoveRemote` plus an update over the old bytes, which also broke the
promise of `upload-keep` that a local delete stays a server copy. Scenario S8 (`tests/chaos_inode_reuse.rs`) is the test.

**Rule (`plan.rs`, `fid_proof`, step 1 of `match_local`).** A match on the number binds only with a second proof:

| Both entries | Second proof | Result |
|---|---|---|
| a creation time (`born`) is known on both sides | equal: the same file. Different: another file that got the number | bind / do not bind |
| a file, a creation time missing on at least one side | the bytes: equal hash binds (a rename without an edit), another hash does not | bind / do not bind |
| a file not settled yet (no usable bytes) | none yet | bound but held: nothing is planned for it this round, and its item is not read as missing; decided when settled |
| a folder, a creation time missing on at least one side | what it holds: it binds when the base folder holds no file, or a file that it held is found inside it (bound by the rules above) | bind / do not bind |
| an entry that could not be read | none | bound and held, as before |

An entry that does not bind leaves its base item free for the path and for the bytes to claim (step 2 and 3), so a safe save
(new inode, same path) is still an edit. Cost of the safe side: a file renamed AND edited in one round, on a platform with no
creation time, is a delete and a create (`upload-keep` keeps the old copy, two-way sends the old one to the server trash).
Folders are decided by content and not by a stricter proof, because every rename of a folder would otherwise become
delete-and-create of its subtree.

**Creation time.** `LocalEntry.born` and `BaseEntry.born` (nanoseconds, `Option<i64>`). Read on Linux with one more `statx`
on the same folder handle and name (only when the system says it filled the field, and only if it names the same inode), and
as `st_birthtime` on macOS and iOS. **Never read on Android**: a call the app sandbox does not allow can end the process with
a signal, and the shared storage rarely has the field; there the bytes are the second proof. `BaseEntry.born` is serialized
only when present (`#[serde(default)]`): no SQL migration, state from an older client reads as `None`, and a newer state read
by an older build just carries an unknown field. The planner's `Adopt` writes it into an old base on the first scan
(backfill); a value already known is never replaced by `None`, unless the inode changed with it.

**Migration cases, all covered by tests:** an old base with an unchanged file is adopted in place, nothing transferred; renamed
without an edit follows by bytes; a number handed to another file is not followed; a platform that stops giving the time keeps
the recorded one and falls back to bytes; a safe save learns its new identity.

Tests: the planner unit tests in `plan.rs` (`a_new_file_with_a_reused_inode...` and following), `chaos_inode_reuse.rs` (each
direction with and without creation times, renames of a file and a folder, an edit in place, a reused folder number, the old
state upgraded in place), `eri-sync-fs/tests/dirfs.rs` (the time follows a rename and differs for a new file), and the
simulation (about half of the simulated clients report no creation time, chosen from the seed so recorded seeds keep their
schedules).

## What the simulation found in the server (fixed in PR #136 unless said)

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

Of those, the trash-slot collision, the `next_seq` restart, the `item` precondition on `/ops` and the op lookup
(`GET /v1/files/{space}/ops/{op_id}`) are in the server now. **Still open on the server**: a folder `x` trashed and then
`x/z` trashed within the same second puts `z` inside `x`'s trash tree; and the ancestors of an item are not in the journal,
so a folder's `dir_rev` is not observable from `changes` (the client reads it with a `stat` before a recursive delete).
Neither is worked around silently in the client.

## Unknown outcomes and the op lookup (client side)

An upload that creates an item records a `PendingOp` (operation id, path, hash, inode, epoch, send time; SQLite kind
`pendop`) BEFORE the request leaves and keeps it until an answer settles it; a quiet round does not erase the operation
ids of pending creates. Every round starts by asking the server what became of them (`Transport::op_lookup`, 200 =
applied, 404 `unknown_op` under the same epoch = never applied, 404 `op_expired` or another epoch = unknown):
applied -> the item is bound to the local file that was sent (by inode, else the only file with those bytes), wherever
that file is now, so a rename since is a move and a deletion since is a deletion; never applied -> forgotten when the file
is gone, else retried with the same id (a fresh one: nothing is left to recover); unknown (another epoch, because the
server forgets operation records across an index rebuild; or older than its records) -> the pending entry stays and the
bytes are NOT uploaded as new: a local file carrying them is quarantined as `unknown_outcome` until a person releases it
or the file is gone. Pending operations are not carried across a lost client database (an explicit limit). Only creates are covered; moves and deletes still rely on the stored
result of a retry with the same id.

## Open (what the simulation still fails)

The authority is "Failure clusters" above and the lists in `rust/crates/eri-sync-core/tests/`:

* `known_failing_seeds.txt`: empty. Every seed below 20,000 passes strict, so `cargo test --workspace` (the `seeds` test, 20,000
  seeds) is the acceptance gate, with nothing skipped. Beyond it, 0 of 1,000,000 fail.
* `blocked_on_server_op_lookup.txt`: empty. The lost-answer seeds are resolved by the lookup; the one that cannot be (a
  rebuild forgot the record) is handled on the client by holding the bytes back.
* `known_failing_seeds_real.txt`: empty. The real store passes 20,000 of 20,000 seeds (it failed 19, all I7 after an index rebuild, until
  the server kept its deletion evidence across `maint::rebuild`: schema v5, table `deleted_evidence`, filled by the rebuild from
  the deleted rows, the replaced versions and its own earlier table; `reconcile` reads it. Hashes only).
* `known_failing_crash.txt`: empty.

## Not done in this phase

* The Tauri/`eri-desktop` UI, UniFFI/Swift/Kotlin, File Provider (F5) and the migration (F3), as agreed.
* A real full-disk test (`mount -t tmpfs -o size=64k`) needs CAP_SYS_ADMIN; the dev container has none. `tests/dirfs.rs`
  injects ENOSPC and the simulation fills the disk; the tmpfs test is item 9 of the Mac checklist (it also runs on any
  Linux box with root).
* The model's folder revision (`dir_rev`) is not the store's (see the differential test): a correct recursive-delete guard is
  exercised against the real store (`sim_real`, the CLI mass-delete test), not by the differential test.
* Clock skew and sleep are not simulated: the engine never compares clocks for correctness (revisions and hashes decide);
  the only clocks are "settled for 2 s" and the stamp in a conflict name.

## The Mac client contract (2026-12-23)

What a UI (the Mac shell, or any other) may rely on. All of it is verified on an Apple M3 (macOS 26): the whole Rust suite of
`eri-sync-core`, `eri-sync-fs` and `eri-files-sync` is green there (APFS, the real server binary built for `aarch64-apple-darwin`).

* **The folder is the primary.** The watched local folder tree is the truth of what the person has; the database in `.eri-sync/`
  is an index that can be lost (a lost index is a resync that quarantines instead of guessing: see "model in one page").
* **`.eri-sync/status.json`** (`eri-sync status --dir D --json` prints it; `state: "never"` before the first pass). The shell reads
  this file, never the database. Written atomically before and after every pass. Fields: `version` (1), `state`, `updated`,
  `last_in_step`, `space`, `device`, `rounds`, `quarantined[{path,why}]`, `blocked[{path,why}]`, `pending_ops`, `parked`, `message`,
  and, only when they apply, `reason`, `mass_delete`, `mass_delete_answer`.
  `state` is one of `never`, `syncing`, `idle` (in step), `waiting` (work left), `offline` (server unreachable: nothing is lost,
  the same operation ids are retried), `revoked`, `root_missing`, `needs_confirmation` (a set of deletions is held:
  `reason: "mass_delete_held"`), `disk_full`. Adding a field is compatible; removing or renaming one raises `version`.
* **A held set of deletions** (the mass-delete guard, above) is what a "Confirm / Restore" screen shows:
  ```json
  "state": "needs_confirmation", "reason": "mass_delete_held",
  "message": "40 deletions of 40 files (100%: 40 on the server, 0 here): confirm before they are applied (set 3f9c0a1b2d4e5f60)",
  "mass_delete": {"digest": "3f9c0a1b2d4e5f60", "count": 40, "on_server": 40, "here": 0, "known": 40, "percent": 100,
                  "recent": 0, "why": "share",
                  "paths": [{"path": "Notes/a.txt", "side": "server", "is_dir": false, "files": 1}, ...], "more": 0}
  ```
  `count` files in all, `on_server` would be deleted on the server (gone here), `here` would go to the sync trash (gone on the
  server); `known` files the folder knows and `percent` the share (at most 100); `recent` what the 24-hour window already held
  (`why: "window"`); `why` is `share`, `cap`, `window` or `resync`. `paths` lists at most 50 deletions sorted by path (a folder
  is one entry with its `files`), `more` how many are not listed. The screen answers with `eri-sync once --dir D
  --confirm-mass-delete=<digest>` ("Confirm") or `--restore-mass-delete=<digest>` ("Restore"): exit 0 or 2 as for any pass
  when the answer was applied, **5** when a set is still (or again) held, **8** when the set changed and the answer named the
  old one. After an answer, `mass_delete_answer: {"digest", "action": "confirm"|"restore", "result": "applied"|"stale"|
  "nothing_held"}` says what became of it (until the next pass without an answer). While a pass runs (`syncing`) the last
  `mass_delete` stays in the file.
* **The shells' «Confirm / Restore» screen.** The Mac app (`MassDeletePanel`) and ERI Archive (`MassDeleteScreen`) show the held set
  (who loses the files, how many, the reason in words, the first paths and «and N more»), with **Restore** as the filled, default
  button and **Confirm** outlined, asking a second time with the number. The answer always names the digest of the set ON SCREEN. The Mac
  runs `eri-sync once --dir D --confirm-mass-delete=<digest>` (or `--restore-...`) and judges it by that command's own exit code (0/2
  applied, 5 held again, 8 the set changed, 7 volume lost; exit 1 with «already working» means another pass is at work and is asked
  again); Android passes `confirm_mass_delete_digest` / `restore_mass_delete_digest` to `eri_sync_pass` and reads the returned status
  (`mass_delete_answer.result`: `applied`, `stale`, `nothing_held`), because the next pass clears that field. A changed digest redraws
  the list and drops a half-made confirmation. Closing the screen answers nothing: the set stays held.
* **Offline** is a state, not an error: a pass that cannot reach the server ends `offline`, the folder keeps being edited,
  `last_in_step` keeps the last good time, and the next pass finishes the same work (test
  `the_status_file_tells_the_shell_what_is_going_on_and_offline_work_is_kept`).
* **Resumable uploads.** A file of 8 MiB or more goes through `POST /uploads`, `PATCH` in 4 MiB pieces (`Upload-Offset`), `POST commit`.
  The session (upload id, path, hash, size) is kept per operation id in `.eri-sync/uploads/<op>.json`: after a cut, a retry (even
  from a restarted process) asks the server for the offset it holds and sends only the rest. Other bytes under the same operation
  id start a new upload. A refusal (412/409/400) discards the session. Conditional writes keep working: an etag becomes
  `base_content_rev` (the etag's first part IS the content revision), `create_only` stays `create_only`.
* **File events as an accelerator.** `eri-sync watch` wakes on FSEvents (changes outside `.eri-sync/`, one second to settle) and
  still scans every `--interval` seconds; `--no-events` turns it off. A lost event costs one interval, never a file.
* **One pass at a time per folder, across processes.** A pass (and `release`) holds an advisory lock on `.eri-sync/lock`; a second
  `eri-sync` on the same folder (a leftover child after a force quit, a hand-run command) is refused with "another eri-sync is already
  working on ..." and `watch` tries again at its next turn. The lock is the file's, so a killed owner frees it. `release` writes
  `.eri-sync/reopen` so that a running `watch` reads the decision before its next pass.
* **A vanished volume ends the process cleanly.** The state database uses a rollback journal with no memory mapping (WAL's mapped
  `-shm` file would SIGBUS the process when an external disk is force-detached). Before every pass, and after a failed one, the
  folder and the state folder are checked (reachable, same device as at the start); if not, `.eri-sync/status.json` (when still
  writable) says `volume_lost` with the reason, nothing is sent to the server, and `once` / `watch` exit with code **7**. Start again
  once the volume is back; a shell that restarts the engine after any other exit retries as for any stop.
* **One `watch` per folder, for its whole life.** `watch` takes a second advisory lock, `.eri-sync/watch.lock`, before it opens the
  state and keeps it until it ends (the system frees it when the process dies, so there is no PID file to judge). A second `watch`
  on the same folder prints "another eri-sync watch is already running on ..." and exits with code **6**. `once` and `release` are
  not watches and still run next to one, one pass at a time. The database counts its committed batches in `meta/gen`; every pass
  compares it with the number it loaded and reads the state again when another process committed in between, so a `watch` never
  plans from a stale copy. The Mac shell keeps the PID (and start time) of each child in `watch-pids/`, ends its children when the
  app quits, and at the next start takes over a watcher it finds alive (or ends it when it is an older copy of the engine).
* **TLS.** `https://` addresses work (rustls with the `ring` provider, the Mozilla roots built in, no system OpenSSL; the name in the
  certificate is always checked). A server behind a private authority: `eri-sync init ... --ca-file ca.pem` (a PEM with one or more
  certificates, read at each start; an unreadable file is an error, never a silent fallback). Tests: the real server behind a TLS front
  with a throwaway certificate: a trusted private authority works (listing, download, resumable upload); an unknown authority and a
  certificate for another name are refused at the handshake. The macOS Keychain's own trust (a root added in Keychain Access) is NOT
  read: use `--ca-file`.
* **Token in the Keychain (2026-12-25).** `eri-sync init --token-keychain-account A [--token-keychain-service S]` (instead of
  `--token-file`) keeps the device token out of `.eri-sync/config.json`: the file holds `"token": ""` and
  `"token_keychain": {service, account}`, and the engine reads the item at each start through `/usr/bin/security find-generic-password -w`
  (the token is never on a command line; `save_config` never writes it back). `ERI_SYNC_SECURITY_BIN` replaces the binary in tests.
  A file with the token in it still works (Linux, a Mac without the shell). **Not yet tried on a real Mac** (the Mac was not reachable): that a
  LaunchAgent in the GUI session can read the item without a prompt is expected, since the reader is `security` itself.
* **Token not kept by the Android library (2026-12-27).** The app sends the device token on every pass (`eri_sync_pass`), so the library
  never stores it in `config.json` (`"token_external": true`, `"token": ""`): shared storage can be read by other apps. A folder set up by an
  earlier version keeps a clear copy only until its next pass, which rewrites the file without it (no new sign-in). The file is created
  with mode 0600 from the start. A folder with `token_external` cannot be started by the CLI without a token from the caller.
* **Plain `http://` only to this machine.** `http://` is accepted for `localhost`, `127.0.0.0/8` and `::1`; any other host is refused by
  `init` and by `HttpTransport::new` (the device token would cross the network in the clear). Use `https://` (`--ca-file` for a private authority).
* **Not in the client yet:** packages as opaque units, Finder tags. The Mac shell starts and stops
  `eri-sync` as a child process, or installs a LaunchAgent for a folder.

## The Mac checklist (what needs the owner's Mac, in order)

`DirFs` uses only POSIX calls (`std::os::unix`), so it should build on macOS, but that was **not** checked here (no Darwin target in the dev image): item 1 is the first thing to do. What follows is behaviour only a real Mac shows.

1. **(done 2026-12-23, green)** **Build and run the Linux suites on the Mac** (`cargo test -p eri-sync-core -p eri-sync-fs`): the CLI tests start the
   server binary, so build `eri-files-server` for `aarch64-apple-darwin` first. Expect failures only in the items below.
2. **APFS case-insensitivity** (`case_insensitive: true` is the default on macOS in `eri-sync init`): `a.txt` -> `A.txt` is
   a rename of the same inode (`DirFs::rename` allows it by comparing dev/ino); two server names with one key must show up
   as `hidden_to_ci_client` and not be downloaded. Check with `Report.pdf` / `report.pdf` created on the server by WebDAV.
3. **NFC/NFD**: APFS keeps the bytes of a name, HFS+ normalises; Finder and Safari hand back NFD. Create `é` both ways in
   Finder and from the shell; the planner treats them as one name (`same_name`), the server keys on NFC. Confirm no
   upload/delete loop.
4. **File ids**: `st_ino` on APFS is stable across renames and **reused after delete**; confirm a delete-then-create does not
   make the planner see a move+edit (it is safe, but check the op log).
5. **(done 2026-12-23: `eri-sync-watch`, test on the Mac)** **FSEvents** as an accelerator only: wake `once` when a scan is due; the periodic scan stays the truth (do not add the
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
11. **Gatekeeper / notarisation / launchd**: signing the binary, a LaunchAgent plist, Keychain for the device token (done: the
    token is in the Keychain and the agent's engine reads it; check on the Mac that the agent starts at login with no prompt).
12. **(implemented 2026-12-23: rustls, `--ca-file`; still to try)** **TLS**: check against the real server behind Caddy with its real certificate (a public one needs nothing; a private one needs `--ca-file`).
13. **Time Machine / iCloud Drive / Spotlight**: exclude `.eri-sync/` from Spotlight (`.metadata_never_index`), decide about
    Time Machine; do not put the synced folder inside iCloud Drive.
14. **Five days of real use** (plan F2 (g)) on one real folder, then decide 10,000-file timings (plan F2 (d)): a first scan
    hashes every file once; the cache (`path, size, mtime, inode`) makes the next scans read nothing.
