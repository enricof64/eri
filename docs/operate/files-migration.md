# Moving files into ERI Files from a WebDAV file server (operator runbook)

Tool: `scripts/eri-files-migrate` (binary `eri-files-migrate`, `rust/bins/eri-files-migrate`). Design of the destination:
[eri-files.md](../dev/eri-files.md). Hosts, spaces and paths below are invented (`files.example.test`, `family`).

**Nothing here is urgent and nothing runs by itself.** The tool is a client that you start by hand. Without `--apply` it only
reads the source and prints counts. The previous WebDAV file server is **never written to, renamed from or deleted from**: the
only requests the tool can build toward it are `PROPFIND`, `GET` and `HEAD`, and the tests assert that no other method ever arrives.

## What it does

- Lists the source tree (`PROPFIND`, one folder at a time), reads each file (`GET`, continued with `Range` + `If-Range` after a
  cut), and writes it into an ERI Files **space** through the resumable upload API (`/v1/files/<space>/uploads`) with a device
  token (`erif_...`). The destination checks the size and the BLAKE3 hash at commit: a copy that differs is refused, not stored.
- Keeps the **modification time** of each file (`mtime_ns` on the upload). Folders get the time of their creation. This needs a server built from the #398 change or newer: an older server ignores the field and the files get the time of the upload, with no error. Check the server version before a real move.
- Computes **SHA-256** of every file it copied and keeps it in the state file, for the verification step.
- Is **resumable and idempotent**: the state file (JSON lines, mode 0600) records, per file, an operation id, the upload session,
  and the result. Stop it at any time (`Ctrl-C`, a reboot, a network cut) and start it again: finished files are skipped without
  being read, a half-downloaded file continues from the byte it had, a half-sent upload continues from the offset the server
  holds. If the state file is lost, a second run finds the same bytes already in place (counted `already_there`) and writes nothing twice.
- **Never overwrites.** A name that already exists in the destination with other bytes is reported (`problem_dest_differs`) and left
  alone. A source file that changed *after* its copy is reported (`changed_since_copy`); `--update` makes it a new **version** of the
  copy (the old bytes stay in the version history of the space), and only when the copy was made by this tool.
- A file that **changes while it is being copied** (the size, time or ETag differs before and after the download) is not stored:
  it is counted `changed_during_copy`, the exit code is 2, and the next run takes it.
- Maps names the way the sync clients need: Unicode NFC, characters that Windows and macOS refuse (`\ : * ? " < > |`, controls)
  become `_`, a trailing dot or space is dropped, a device name (`CON`, `NUL`...) gets a `_` in front, a name over 255 bytes is
  cut (extension kept, a short hash added so two long names stay two). Two names that the destination treats as one (case, or NFC against NFD) get `name (2).ext`: the first in
  sorted order keeps the plain name. `--keep-reserved` and `--no-nfc` switch the first two off. Counters: `renamed_sanitized`,
  `renamed_collision`, `long_names`.
- Skips and **counts**: excluded names (`skipped_excluded`), folders and files that no mapping rule covers (`skipped_unmapped`),
  and entries that the server lists but cannot give as bytes, which is what a symbolic link or a special file looks like over WebDAV
  (`skipped_symlink_or_special`). Empty folders are created (`empty_dirs` counts them in the source).
- Prints **only counts and codes**: no file name, no URL, no host, no secret. Names exist in two places only: the state file and,
  if you ask for it with `--report-file`, a detail file (mode 0600). Treat both as personal data and delete them when the move is closed.

What it does not do: copy permissions, shares, comments, tags, version history, the trash, or calendar/contact data of the source;
set the time of folders; follow redirects; delete anything anywhere.

## Secrets

Only through the environment or files, never on the command line:

| Variable | Meaning |
|---|---|
| `ERI_MIGRATE_SOURCE_URL` | the WebDAV folder to read, `https://files.example.test/dav/files/someone` (the path is part of the URL; nothing is assumed about its layout) |
| `ERI_MIGRATE_SOURCE_USER`, `ERI_MIGRATE_SOURCE_PASSWORD` or `ERI_MIGRATE_SOURCE_PASSWORD_FILE` | Basic credentials of the source: use an **application password** of a read-only account if the server offers them |
| `ERI_MIGRATE_DEST_URL` | the ERI Files server, `http://eri-files:8795` on the installation network |
| `ERI_MIGRATE_DEST_TOKEN` or `ERI_MIGRATE_DEST_TOKEN_FILE` | a device token made for this job: `eri-files device-add --name migration --scope <scope>`; revoke it at the end (`DELETE /v1/files/devices/<id>`) |
| `ERI_MIGRATE_CA_FILE` | a PEM file with an extra certificate authority, for a source behind a private CA |

The source password is never sent over plain `http://` to another machine: use `https://`, or pass `--allow-plain-http` knowing the password then crosses the network readable. `localhost` is always fine.

The same `NAME` / `NAME_FILE` convention as every ERI service. `https://` goes through rustls with the built-in public roots; the certificate name is always checked.

## The mapping file

`--mapping map.json` is where the **new folder structure** is applied. Nothing in the tool depends on the structure of the source.

```json
{
  "version": 1,
  "rules": [
    {"from": "Documents/Tax",  "space": "family",   "to": "Money/Tax"},
    {"from": "Documents",      "space": "family",   "to": "Archive"},
    {"from": "Photos",         "space": "personal", "to": ""}
  ],
  "exclude": [".DS_Store", "Thumbs.db", "*.tmp", "~$*", "cache/"]
}
```

- A rule maps a source folder to a folder of a space (`""`: the root of the space). The **longest** matching `from` wins, so
  `Documents/Tax` goes to `Money/Tax` while the rest of `Documents` goes to `Archive`. `from: ""` takes everything the other rules leave.
- Whatever no rule covers is **not copied** and is counted. Nothing goes to a default space.
- `exclude`: a pattern without `/` matches a name at any depth; with `/` it matches the whole path from the source root; a trailing
  `/` matches folders only; `*` and `?` stay inside one name, `**` crosses folders. `--exclude PATTERN` adds more.
- The spaces must exist and the token must be able to write to them (`eri-files space-add --name N --scope S`, see [eri-files.md](../dev/eri-files.md)).
  The tool checks that before it copies the first byte.
- Changing the mapping and running again copies what the new mapping needs and **leaves what an earlier mapping already copied where
  it is** (it is not moved or deleted: the tool never deletes). Do the pilot in a **throwaway space** or with the final mapping.

## Stages

Run every command from a host with a fast, quiet path to both servers. Put `--spool` and the state file on a disk with room for the
largest file of the source, **not** on a RAM disk (a file waits there between the download and the upload). `--rate-mbit` limits
each direction; `--quiet-hours 07:00-23:00` stops copying in that window (local time) and waits until it ends.

### 1. Inventory (dry run)

```
export ERI_MIGRATE_SOURCE_URL=... ERI_MIGRATE_SOURCE_USER=... ERI_MIGRATE_SOURCE_PASSWORD_FILE=...
scripts/eri-files-migrate run --mapping map.json --state /mnt/cache/appdata/migrate/state.jsonl
```

Reads folder listings only (no file is downloaded; the destination is not contacted; no state file is written). Read the counts:

| Counter | What to look at |
|---|---|
| `files_total`, `bytes_total`, `dirs_total` | does it match what you know of the source (the file server's own statistics)? |
| `skipped_unmapped` | **should be what you meant to leave behind**: every folder or file no rule covers |
| `skipped_excluded`, `skipped_symlink_or_special` | the exclusion list at work; links are listed here, decide what to do with them |
| `renamed_sanitized`, `renamed_collision`, `long_names` | names that will differ in the destination; `--report-file` names them (open it only on a private disk) |
| `incomplete_listing`, `problem_list_*` | a folder that could not be listed: the plan is incomplete, fix the cause and run again |
| `empty_dirs` | empty folders that will be created |

Exit code 0: nothing wrong. 2: at least one problem. 64: a usage error. Run it as often as you like.

### 2. Pilot with one small folder

Make a **pilot mapping** with one rule for one small folder (a few hundred files), pointed at a throwaway space. Then:

```
scripts/eri-files-migrate run --mapping pilot.json --state pilot-state.jsonl --apply --spool /mnt/cache/appdata/migrate/spool
scripts/eri-files-migrate verify --mapping pilot.json --state pilot-state.jsonl --full
```

Open the space in the web app and on a phone, check names, dates and a few documents with your own eyes. Delete the throwaway space
(or keep it until the end). To test resume: stop the run in the middle (`Ctrl-C`), start it again, and see `already_done` count what was finished.

### 3. Full run, in the night

```
scripts/eri-files-migrate run --mapping map.json --state state.jsonl --apply \
  --spool /mnt/cache/appdata/migrate/spool --rate-mbit 200 --quiet-hours 07:00-23:00 --report-file report.jsonl
```

- Start it under `nohup` or a terminal multiplexer. It is safe to interrupt and to start again: the state file is the memory.
- `--max-files N` makes a run stop after N files: use it to do the first night in slices.
- Free disk space of the destination: the server refuses an upload that does not fit (`507`, counted as `problem_dest_...`); the space quota counts too.
- The document pipeline of the Files server (text, classification) queues work for every new file. Decide **before** the night whether it may
  run at the same time (CPU, OCR service): `ERI_FILES_WORKERS` is its knob.
- Everything that ends in `problem_*` or `changed_during_copy` is retried by simply running the same command again.
- A file larger than the server's `ERI_FILES_MAX_UPLOAD_MB` is refused when its upload is opened (`problem_dest_upload_open_413_too_large`), a full quota with `..._507_...`. These refusals are final: the tool does not retry them within the run (the file is fetched once, then dropped from the spool). Raise the limit or the quota on the server first, then run the same command again.

### 4. Verification

```
scripts/eri-files-migrate verify --mapping map.json --state state.jsonl --sample 200
scripts/eri-files-migrate verify --mapping map.json --state state.jsonl --full        # reads everything back: hours
```

`verify` lists the source again (counts and `remaining_files`: files the mapping needs that are not yet copied), then reads back from the
destination a fixed pseudo-random sample of the copied files (all of them with `--full`), computes their SHA-256 and compares it with the one taken
from the source at copy time (`check_ok`; `problem_check_mismatch` and `problem_check_missing` are failures), and asks the source (`HEAD`) whether each file is still
the one that was copied (`source_changed_since_copy`). Also run `eri-files verify` and `eri-files health` on the Files server itself. The run is **done** when:
`remaining_files=0`, no `problem_*`, `check_ok` equals `checked`, and the counts of `files_total` / `bytes_total` match the source's own statistics, minus what you decided to leave out.

### 5. Cutover checklist

Do this only when you decide the old server is retired; the tool does not do any of it.

1. A last run of stage 3 (it copies what changed since), then stage 4.
2. Ask everyone to stop writing to the old server; run stage 3 once more.
3. Point the sync clients and the people at the ERI Files addresses and the new folders; check on each device that it syncs.
4. Re-point the document ingest (below).
5. Keep the old server **read-only, untouched, for a safety period** you choose. Revoke the migration token (`DELETE /v1/files/devices/<id>`, or from the devices list of the app) and delete the state and report files.

### Rollback

There is nothing to roll back in the source: the tool never changed it. If the result is not what you want, delete the destination spaces
(or the folders the tool created) and start again; the state file of the failed attempt must be deleted with them, or the tool will believe the files are there.
Anything the tool wrote is in ERI Files' own trash and version history for the retention period.

## Re-pointing the document ingest

The documents of the old server are indexed by the Second Brain (RAG) under a document id that is built from the **path**. In ERI Files the
file ingest is the pipeline of the Files server (read, OCR, classify, deadlines, review). Stage 6 of that pipeline, which writes into the RAG, is **off**
(`ERI_FILES_STAGE6`) until the cutover. The order:

1. Copy with the **same relative paths** if you want the existing RAG entries to stay valid: a mapping with `{"from": "", "space": "...", "to": ""}` keeps every path.
   The href check of [eri-files.md](../dev/eri-files.md) (`golden-check`) proves that the ids of the RAG are the ones the Files server will use; `missing=0` is the condition.
2. With a **new structure the ids change.** Then the old RAG entries of the file source describe paths that no longer exist. The pipeline will index
   the files under their new paths; the old entries have to be retired once, after the cutover, by whoever runs the Brain (a re-index of the file source). Do not turn stage 6 on
   before the copy is verified and the structure is final, or the index is written twice.
3. Turn stage 6 on (`ERI_FILES_STAGE6`, `ERI_FILES_RAG_URL`, `ERI_FILES_RAG_TOKEN`) and switch the old file-source connector of the ingest off in the same change.
4. Scanned documents (letters, invoices) are classified by the pipeline of the space they land in; the classification a person corrects is kept and
   becomes an example. Folders the pipeline must not read carry a `.nobrain` file: put them in the mapping as folders of their own **before** the copy.

## Questions about the new folder structure (to answer before stage 3)

1. **Same structure, or new?** Copying with the same paths keeps every document id, share link and bookmark that points into the old server (and the href test applies).
   A new structure is a clean start but retires them. Which one, and if new: is the reorganisation done by the mapping (rules) or by hand in ERI Files afterwards?
2. **Spaces.** Which spaces exist (personal, shared with a partner, family, a project) and which scope owns each? One space per person plus a shared one is the usual shape. Who may write where?
3. **Top folders.** For every top folder of the source: which space, which folder, or *left behind*? (`skipped_unmapped` from stage 1 is the list.)
4. **Shared folders.** Folders shared with other people at the source: shares are **not** copied. Which should become folder shares in ERI Files, with whom, read or write?
5. **What is not worth copying.** Caches, thumbnails, sync-client leftovers, trash, application databases, duplicates: the `exclude` list. Anything with a size you do not recognise?
6. **Photos and media.** Do they go to ERI Files at all, or stay in the photo service? A big folder changes the night's plan (`bytes_total`, disk space, time).
7. **Documents that must not be read by the assistant.** Which folders get a `.nobrain` file (health, legal, private)?
8. **Names.** Accept the automatic cleanups (NFC, reserved characters, collisions numbered), or rename at the source first? Look at `renamed_*` counts and the detail file.
9. **Links and special files.** What should happen to the entries counted as `skipped_symlink_or_special`?
10. **When.** Which night, how fast (`--rate-mbit`), which hours are quiet, and who is told to stop writing to the old server for the last run?
11. **Retention of the old server.** How long does it stay read-only after the cutover, and who decides when it goes?
12. **Where the bytes live.** The default volume of the archive (a large disk under parity) or another volume for some spaces (`space-add --volume`)? A space already created can be re-homed later, offline, with `space-move` (see [eri-files.md](../dev/eri-files.md)); `meta.sqlite` stays on the first volume. Quotas per space?

## Importing a document manager

Contract and what is (and is not) promised about the Second Brain index: [eri-files-docmanager-import.md](../dev/eri-files-docmanager-import.md).
Same tool, other source: `scripts/eri-files-migrate paperless <run|verify>`. It copies the **originals** and carries the metadata
(correspondent, type, tags, date, amount, notes) into the per-file `doc` record, so the Info sheet and the filters work from the first day.
The source is read with `GET` only: use a read-only account. Dry run unless `--apply`.

```
export ERI_MIGRATE_PAPERLESS_URL=... ERI_MIGRATE_PAPERLESS_TOKEN_FILE=/private/token
export ERI_MIGRATE_DEST_URL=... ERI_MIGRATE_DEST_TOKEN_FILE=/private/dest-token
scripts/eri-files-migrate paperless run --config import.json --state state.jsonl                       # inventory, nothing written
scripts/eri-files-migrate paperless run --config import.json --state state.jsonl --apply \
  --identities-out identities.jsonl --spool /mnt/cache/appdata/migrate/spool --quiet-hours 07:00-23:00 --rate-mbit 200
scripts/eri-files-migrate paperless verify --config import.json --state state.jsonl --sample 100
eri-files identity-import --file identities.jsonl            # on the Files host; add --apply to write
```

```json
{
  "version": 1,
  "owners": [
    {"user": "*", "tags": ["family"], "space": "family", "owner": "family"},
    {"user": "alice", "space": "personal-alice", "owner": "alice"}
  ],
  "folder": "Archive/{year}/{correspondent}",
  "name": "{date} {title}",
  "amount_field": "Amount",
  "skip_tags": ["inbox"],
  "exclude_tags": ["do-not-copy"]
}
```

- `owners`: the first rule that matches wins. `user` is the source account (`""`: documents without an owner, `*`: any); `tags` (optional)
  must include one of the document's tags; `space` is where the file goes; `owner` is the user the **Second Brain ingest** routes the
  document to (it goes into the identity, so it must be what the ingest does, not what the space is called). A document no rule covers is
  **skipped and counted** (`skipped_unmapped_owner`), never sent to a default space.
- Templates: `{year} {month} {date} {correspondent} {type} {title} {id}`. `no_correspondent`, `no_type` and `undated` set the fallback words.
- `amount_field`: the name of the monetary custom field that becomes `amount` and `currency`; `no_amount` counts the documents without it.
- Counters worth reading in the dry run: `skipped_unmapped_owner`, `skipped_excluded_tag`, `no_correspondent`, `no_date`, `renamed_collision`,
  `custom_fields_not_carried`, `notes_truncated`. After `--apply`: `problem_checksum_mismatch` (the bytes did not match the source's own
  checksum, nothing was stored; run again), `meta_updated` (a later edit in the source re-sent as metadata: the file is never moved).
- **Keep the document pipeline's stage 6 off** (no indexer configured) until the cutover: otherwise every file is indexed again under `/files/...`.
  The Python ingest stays authoritative, and the import never writes to the index.
- Do the pilot with `--max-files 20` into a throwaway space, open it in the web app, check one Info sheet, then run the rest.

