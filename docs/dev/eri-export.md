# ERI export: one mechanism, one manifest

Every module (files, mail, contacts and calendar, finance, brain, ...) can contribute an exporter that writes its
data as **plain, tool-independent files** (JSON Lines, JSON, Markdown, vCard, iCalendar, the original documents).
`scripts/eri-export.py` runs the exporters, writes one `MANIFEST.json` and can check it later. It adds a way out of
ERI next to the backups; it does not replace them. Standard library only; nothing is installed or scheduled by
the repository.

```
eri-export.py run     --config export.json [--module NAME ...] [--dest DIR] [--keep N]
eri-export.py verify  DEST/<generation> [--max-age-h H]
eri-export.py restore DEST/<generation> --config export.json --module NAME [--apply]
eri-export.py list    --config export.json
```

`run` exports all configured modules, or only the ones named with `--module`. Exit code 0 = all fine, 1 = a module
failed (the others are still delivered) or a check failed, 2 = usage or config error.

## Layout

```
DEST/
  latest -> 20261227-040000          link to the newest generation
  20261227-040000/
    MANIFEST.json  README.txt
    <module>/...                     the files of each module, folders as the exporter wrote them
```

A generation is written under `.tmp-*` and renamed when complete, so a reader never sees a half generation. The
last `keep` generations (default 4) are kept. Folders are `0700`, files `0600`.

## Configuration

A JSON file (`--config`, or `ERI_EXPORT_CONFIG`). Paths and commands live **only** here, never in the repository.

```json
{
  "dest": "/srv/eri-export",
  "keep": 4,
  "modules": {
    "contacts": {"kind": "tree", "source": "/srv/pim-mirror", "restore": ["/opt/restore-contacts.sh"]},
    "mail":     {"kind": "command", "command": ["/opt/export-mail.sh"], "scope": {"owner": "alice"}},
    "brain":    {"kind": "python", "path": "/opt/brain_exporter.py", "options": {}}
  }
}
```

Module names are lower case (`a-z0-9_-`). Common keys: `scope` (below), `restore` (below), `version` (the module's
own data-format version, a string, default `"1"`), `allow_empty` (a module with no files is an error unless true),
`opaque` (a list of folders inside the module that hold a person's own files: they are hashed and sized but never parsed
or scope-checked, because a person's own `.json` or `.jsonl` can be anything; the list is kept in the manifest).

## Exporter kinds

| kind | what it does |
|---|---|
| `tree` | copies a folder of plain files that a module already mirrors (`source`). Symbolic links are refused. |
| `command` | runs an argument list (no shell) that writes its files under `$ERI_EXPORT_OUT`. It reads its own credentials; the script never passes secrets and never echoes the command's output. It may write `.export-info.json` (`{"records": N, "version": "2"}`) to say what the source declared. |
| `python` | loads the file `path` that defines `export(out_dir, options) -> dict`; the dict may carry `records` and `version`. |

The value `records` is what the **source** says it exported. When present it must equal what was written, or the
module fails: a silent truncation cannot pass.

A `python` exporter may raise its own exception and set `eri_export_public = True` on it: its text (written by the
exporter, never carrying data) then reaches the manifest; any other exception shows only its type.

A failing module leaves nothing on disk, appears in the manifest as `status: "error"` with a short message (never
data), and makes `run` and every later `verify` of that generation exit 1.

## The manifest

`MANIFEST.json` holds no content, only: `format_version`, `tool_version`, `generation`, `created_at`,
`content_sha256` (a hash over module/path/sha256, so the same data gives the same value whenever it is exported),
and for each module `kind`, `status`, `version`, `restore` (`hook` or `none`), `scope`, `counts`
(`files`, `bytes`, `records`, and `records_declared` when the source gave one) and `files`
(`path`, `bytes`, `sha256`, and `records` for formats we can count: `.jsonl` lines, `.vcf` cards, `.ics` calendars).

## Scoping

A module may declare `"scope": {"owner": "alice", "keys": ["user_id", "owner"]}`. Every `.jsonl` row that carries one
of those ownership fields must equal the owner, otherwise the module is **not written** (`SCOPING` in the manifest).
This is a structural check on fields, not a text search. `verify` repeats it on the files, so a row added later
with a re-aligned manifest is still found. Export one person or one shared space per module entry; never mix them
in one folder.

## `verify`

Needs only the generation folder (no config, no source, no network). It recomputes size and sha256 of every
file, parses every `.jsonl` and `.json`, checks that `BEGIN`/`END` of each `.vcf`/`.ics` match, re-counts the
records, repeats the scoping, checks `content_sha256`, refuses manifest paths that leave the folder, reports
files and folders that the manifest does not list, reports modules that failed at export time, and with
`--max-age-h` the age of the generation.

## Restore and rebuild hook contract

Restoring is **a hook the module owns**; the exporter only guarantees what it is given. `restore` first runs
`verify` and refuses an inconsistent generation. Then it runs the module's `restore` argument list (a list, no shell)
with this environment:

| variable | value |
|---|---|
| `ERI_EXPORT_MODULE` | the module name |
| `ERI_EXPORT_MODULE_DIR` | the folder of that module inside the verified generation (read only, treat as such) |
| `ERI_EXPORT_MANIFEST` | path of the manifest |
| `ERI_EXPORT_APPLY` | `0` (default, dry run) or `1` (`--apply`) |

A hook must: change nothing when `ERI_EXPORT_APPLY=0` and print what it would do; be idempotent (running it twice
gives the same state); exit 0 only when the module's data is complete; never print row content. Its exit code is
the command's. A module without a hook is reported as "readable but not re-importable", honestly, at every call;
the manifest says `restore: "none"`. Add a hook only when there is a real importer that has been tried.

## Adding a module

1. Write the exporter (a `command` or `python` file, or point `tree` at an existing mirror). Plain formats only.
2. Add the entry to the config; run `run --module NAME` into a scratch folder with invented data.
3. `verify` it, and write a test that runs the exporter on invented fixtures.
4. If a re-importer exists, add the `restore` hook and test it with `ERI_EXPORT_APPLY=0` and `1`.

## The module exporters (`scripts/export-modules/`)

Five ready exporters, all `python` kind, standard library only, one module entry **per person** (or per shared scope).
`scripts/export-modules/example-config.json` shows the five entries with invented paths. Secrets (tokens, service headers)
are read from files named in the config, mode 0600 or stricter, and are never printed, put in the manifest or in an error;
`http` is accepted only to loopback or private addresses; redirects are not followed; every answer is size-capped.

| module file | source | what it writes | restore hook |
|---|---|---|---|
| `files.py` | the Files tree on disk (`<volume>/spaces/<space>`), for the spaces the config lists for that person | `spaces/<space>/...` (reflink-or-copy, **never a hardlink**), `files-index.jsonl` (space, path, bytes, sha256), `export-notes.json`; nothing named `.eri*` or `*.eri-part`, no symbolic links; use `"opaque": ["spaces"]` | copies missing files back under `--target`, never overwrites a file that differs (exit 1), then say `eri-files scan` |
| `pim.py` | the plain-file mirror of eri-pim (`ERI_PIM_EXPORT_DIR`), one owner | `addressbooks/<owner>/`, `calendars/<owner>/` (`.vcf`, `.ics`), the owner's `brain-data`, a root `manifest.json` filtered to those collections, `contacts-calendar.zip` (deterministic). Fails when `_all.vcf` and the card files disagree (the mirror is behind) | `eri-pim rebuild contacts-calendar.zip` (the zip, because `rebuild` reports any file its manifest does not list as an orphan and exits 3), `--dry-run` unless applied; only the closing count line is printed |
| `finance.py` | the finance service's `portfolio/export` route, called as that person | the `eri.finance.portfolio.export/v1` files, checked against the package's own manifest (sha256, rows). Optional `age_recipients_file`: public recipients only; each file goes from memory straight into age and is written only as `*.age` (no plain copy on disk) | validates in a dry run; applies only through an `--importer` the operator configured (no importer is assumed); `--identity` for encrypted files |
| `mail.py` | brain-assist mail routes (`/v1/mail/mailboxes/{m}/export`), with the person's token | `mailboxes/<id>/mail.mbox` or `eml/NNNNNN.eml` (or `index.jsonl` for an index-only mailbox), `mailboxes.jsonl`; message counts are checked against the server's; `"dry_run": true` writes counts only, no mail | the import routes: upload, plan (counts); with apply, confirm into a new archive |
| `brain.py` | `GET /v1/admin/export/{user\|space}/{id}` of eri-brain-api | the JSON Lines layers, `profile.json`, `settings.json`, `assist.json`; the archive's manifest and README as `source-*`. Fails when a layer could not be read (unless `allow_gaps`), a row count differs, or a row belongs to a scope outside the archive's own `scopes` (a person's export includes the person's agents, so do not use the generic `scope` key here) | none: no importer for this format has been tried, the manifest says `restore: none` |

Things to know before scheduling the mail module:

- The mail routes accept only the person's **own interactive session** (`require_person`: never a token an agent holds, never the
  LAN break-glass). A plain bearer token is answered 403 and the module says so. An unattended run therefore needs a decision:
  run it from the person's own session, or add a narrowly scoped export credential on the server.
- The export route allows 3 exports a minute per person; the module waits out a 429 (`rate_wait_s`, `rate_retries`).
- Each real export leaves a plaintext copy in the person's mail store on the server for an hour at most (removed after the download or by the worker sweep). `dry_run` does not.
- Only `finance.py` offers `age_recipients_file`: the others write potentially huge files and would need a streaming encryptor.

Every one of them is tested on invented data and fake local services in `tests/test_eri_export_modules.py`. The Files
server also has its own `eri-files export --space N --to DIR` (a copy checked by hash); it can be used as a `command`
exporter instead of `files.py` when the tree is only reachable through the server. `age_recipients_file` is the only
encryption: the private key must not live on the machine that makes the export.

Not covered: scheduling (the operator's cron), encryption of copies leaving the machine (encrypt the generation
folder with the tool you use for backups), and personal-data erasure: an export is another copy, so an erasure
procedure must also remove the person's module entries from kept generations (keep `keep` small).

Tests: `tests/test_eri_export.py`, on invented data only.
