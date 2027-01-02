# sync-chaos

Server-side chaos and fuzz scenarios for the ERI Files sync engine (`eri-sync` against a real `eri-files` server).
Each scenario sets up throw-away folders, starts a private server on `127.0.0.1` with a token it mints itself, provokes
one kind of trouble, and checks two things: the **expected outcome**, and that **no data was lost** (the SHA-256 of every
byte string the test wrote and did not delete on purpose must still exist somewhere a person could recover it from: the
server tree, its trash and versions, any folder, or a local trash).

Everything uses invented data. Nothing here can reach a real server or a real folder.

## Run it

```sh
scripts/sync-chaos/container.sh            # everything, in a loopback-only container (recommended)
scripts/sync-chaos/container.sh --ids S1,S8
scripts/sync-chaos/container.sh --strict   # known-failing scenarios count as failures
```

`container.sh` builds the two binaries offline, runs S8-S10 as root and S1-S7 as uid 1000 (`chmod 000` does nothing to
root), with a 1 MiB tmpfs for S7, under `nice`, `ionice` and the shared heavy-job lock. Without a container, build
`eri-sync-fs` and `eri-files-server` yourself and run `scripts/sync-chaos/run-all.sh` (set `ERI_SYNC_BIN` and
`ERI_FILES_BIN` if they are not in `rust/target/debug`). `python3` and `sha256sum` are required.

## Scenarios

| ID | What it does | Expected |
|----|--------------|----------|
| S1 | `chmod 000` on a sub-folder, then on one file (read by a fresh process) | no deletion on the server, entry reported as blocked, quiet again after `chmod` back |
| S2 | a symlink takes the place of a synced folder (and of a name the server has) | nothing written through the link, nothing deleted |
| S3 | delete 100%, 50% and ~19% of folders of 10 to 1200 files in one pass | large deletions wait for confirmation (exit 5); small ones go through |
| S4 | hostile proxy: no `Content-Length`, chunked, truncated, HTML 200, empty 200, early close, slow; a second device keeps writing | a damaged answer is a network error, never a deletion or a parked upload; sides agree afterwards |
| S5 | `kill -9` of `once` at random moments while a writer creates/edits/renames/deletes | folder = writer's model = server; no byte lost (`S5_SECONDS`, default 45) |
| S6 | two `watch` processes on one folder plus a writer | no spurious `(conflict ...)` copy; sides agree (`S6_SECONDS`, default 45) |
| S7 | download that does not fit on a 1 MiB filesystem | `disk_full` in the status file, no `.eri-part` left, local files intact |
| S8 | planner test: a freed inode number reused by a new file (`eri-sync-core/tests/chaos_inode_reuse.rs`); fixed, no longer in `known-failing.txt` | never "old item renamed and rewritten"; upload-keep keeps the old bytes |
| S9 | property/path tests for names, ignore rules and the directory seam | see "Not covered" |
| S10 | the seeded simulation at a larger size (`S10_SEEDS`, default 20000) | no failing seed |

## Results and exit codes

A scenario script exits `0` (expectation met), `1` (expectation not met), `2` (**data loss**, always red), `77` (skipped,
with the reason) or `78` (ran, but only partly covers the plan). `run-all.sh` prints a table with one of:

`ok`, `KO`, `DATA LOSS`, `skip`, `partial`, `known-failing`, `FIXED?`.

### known-failing

`known-failing.txt` lists the scenarios that reproduce a bug whose fix is not in `main` yet. While such a scenario fails it is
shown as `known-failing` and does not turn the run red; `--strict` turns it red. When the fix lands the scenario passes and
the table says `FIXED?`: remove its line from `known-failing.txt` in the same PR as the fix (and any `#[ignore]` the scenario's tests carry). **Data loss is never excused** by that file. S4 (hostile proxy, fixed by the strict HTTP client) and S6 (two watchers, fixed by the single-process lock) were removed from the list once they passed on a tree that contains those fixes.

## Adding a scenario

Source `lib.sh`, call `sc_begin NAME`, `sc_server_start`, `sc_folder_init x`, use `sc_write` (it records the hash in the
ledger), finish with `sc_assert_no_loss` and `sc_end`. Cleanup (processes, scratch directory, even `chmod 000` ones) is
done by the trap in `lib.sh`. Register the script in `run-all.sh` and, if it must run as non-root, in `container.sh`.

## Not covered

- S9 is not a fuzz run: there are no `cargo-fuzz` targets yet (names, ignore matching, the HTTP response parser,
  `DirFs::abs`). The script runs the existing property and path tests and reports `partial`.
- S10 uses a perfect simulated filesystem (no unreadable entries, symlinks or vanishing entries), so it cannot show that S1/S2
  are fixed. Each scenario runs for seconds to a minute by default; the long runs of the plan (hours) are the `S5_SECONDS` /
  `S6_SECONDS` knobs.
- Nothing here exercises macOS behaviour (APFS inode reuse, iCloud placeholders, FSEvents, TCC privacy) or the mobile clients.
- S3 does not run the 10,000-file case unless `S3_BIG=1`.
