# ERI Mail: import from a file

`brain-assist/assist/mailclient/import_file.py` brings a person's old mail into a mailbox store as an `import` source. It is a
library with a single entry point, `run_import(store, path, dry_run=True, ...)`; no HTTP route and no UI call it yet (see "Next").

## What it reads

| Input | How |
|---|---|
| mbox / mboxrd file | streamed line by line; a message starts at a `From ` line at the top or after a blank line; `>From ` lines lose one `>` |
| directory of `.eml` | sorted walk, symlinks are never followed |
| Google Takeout `.zip` | each `.mbox` member read as a stream, the archive is never extracted; zip-bomb guard (ratio and total size) |
| `.pst` | refused with `import.pst_unsupported` (see below) |

## Rules

- **Dry run is the default.** It reads everything and writes nothing; the report says how many messages are new, how many are
  duplicates, how many bytes the new ones need.
- **Idempotent.** The message id is `f:` + a hash of Message-ID and date (a message without a Message-ID: a hash of its bytes).
  A second run over the same file stores nothing. A message already in the store under another id (`find_match`) or repeated in
  the file is a duplicate. The same Message-ID with another date is another message.
- **Counts only.** The report, the error codes and the log line hold numbers: no subject, address, label name or path.
- **Quiet.** Only the store's own `upsert`, `put_blob` and `tag` are called. No push, no rule, no model, nothing is written to
  any provider.
- **Labels.** `X-Gmail-Labels` and `X-Keywords` become local tags. `Unread` and `Starred` set the flags; `Spam` and `Trash`
  messages are skipped unless `include_junk=True`. With no unread signal (`Status`, `X-Mozilla-Status`, `Unread`) a message is read.
- **Bounds.** `max_message_mb` per message (default 25), the free-space guard of the store, an optional `max_bytes` quota. A run
  that stops says why (`disk_low`, `quota_reached`); running it again resumes, since every stored message is skipped.
- The raw message is stored sealed (`keep_raw=True`, the default): with no provider to ask, it is the only copy of the body.

## `.pst`

No reader is bundled. The one candidate found, a Rust crate in a third-party workspace licensed `MIT OR Apache-2.0`, is a git-only
dependency (not published on crates.io) from a young project; using it would need a Rust ingestion step in `eri-mail-core` and a
git-source exception in `deny.toml`. Until that is decided, the answer to a `.pst` is "export it to mbox first".

## Next

1. A route that takes a resumable chunked upload into a per-person staging directory, runs the dry run, shows the report, and starts
   the import only on the person's confirmation (same plan-then-confirm pattern as the mode switch).
2. A "file" mailbox kind in the mailbox settings so the imported source shows in the unified inbox with its own chip.
3. Optional `.pst` reader, once the dependency question above is answered.
