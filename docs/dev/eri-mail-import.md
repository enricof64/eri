# ERI Mail: import from a file

`brain-assist/assist/mailclient/import_file.py` brings a person's old mail into a mailbox store as an `import` source. It is a
library with a single entry point, `run_import(store, path, dry_run=True, ...)`. Since the route below it is also reachable over HTTP, from the web client
(Settings, "Import from a file") and from the phone apps (the contract is the last section).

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

## The route, the job and the file mailbox

Off unless `MAIL_IMPORT_ENABLED` is on (next to `MAIL_CLIENT_ENABLED`): every route below answers `404 import.disabled`. Person-only like every mail route (the
person's own session; never a service token, an agent profile or the LAN break-glass). Another person's upload is a `404 import.not_found`.

**Why an upload and not a path in ERI Files.** brain-assist has no mount of the Files volumes and no Files client: it only mints short-lived Files sessions for the
apps (`files_session.py`). Reading a Takeout from a Files folder would mean a new server-side client, a token on behalf of the person and a second authorisation path, for a
file the person has right there. So the source is a chunked, resumable upload. A Files source is the natural next step the day brain-assist can read a person's Files
folder (the library only needs a path, so only the staging step changes).

**The steps** (`/v1/mail/import/…`, errors are `{error:{code,message}}` with the stable codes below):

| Step | Call | What happens |
|---|---|---|
| overview | `GET /import` | `{enabled, limits{max_bytes, chunk_bytes, types, pst:"unsupported"}, imports[]}`: the person's own jobs, newest first |
| create | `POST /import/uploads` `{filename, size}` | only the extension is read (`mbox`, `mbx`, `zip` Takeout, `eml`); the name is never stored or logged. `.pst`/`.ost` is refused here, before any byte, with `415 import.pst_unsupported` ("export to mbox first"). Refused too: `413 import.too_big`, `507 import.no_space` (the file twice over, plus `MAIL_STORE_MIN_FREE_GB`, must fit), `409 import.too_many` (3 pending imports at most) |
| send | `PUT /import/uploads/{id}/chunk?offset=N`, raw body | at most `chunk_bytes` (8 MiB). `N` must be the number of bytes the server holds: otherwise `409 import.bad_offset` with the real `offset`, so an interrupted upload continues from there. Over the declared size: `413 import.too_big`. The last chunk moves the job to `uploaded` |
| state | `GET /import/uploads/{id}` | the job, with `offset`; this is also how to resume after the page or the app was closed |
| check | `POST /import/uploads/{id}/plan` `{mailbox?, include_junk?, keep_raw?, max_message_mb?}` | a dry run in a background thread; poll the job. Ends in `phase: planned` with `report` (counts only, same fields as the library's `Report`) and a `confirm_token`. `mailbox` is an existing file mailbox to add to; none makes a new archive |
| confirm | `POST /import/uploads/{id}/start` `{confirm_token, label?}` | the import runs only with the token the check issued, bound to this person, file and options (`409 import.confirm_required` otherwise, `409 import.not_planned` before a check). `label` names a new archive |
| stop | `POST /import/uploads/{id}/cancel` | takes effect between batches: `phase: canceled`, what was stored stays, running the steps again continues |
| discard | `DELETE /import/uploads/{id}` | removes the staged file and the job; mail already imported stays in its archive |

One import per person runs at a time (`409 import.busy` with `job_id`), and `MAIL_IMPORT_MAX_JOBS` at once on the server (`429 import.server_busy`).

**Phases:** `uploading` (resumable) -> `uploaded` -> `planning` -> `planned` -> `running` -> `done`; also `stopped` (disk low or quota reached: `error` says which, a fresh
`confirm_token` is in the job, start again to continue), `canceled`, `failed` (`error` is a stable code), `plan_failed` (e.g. `import.pst_unsupported` for a `.pst` renamed to
`.mbox`, found by its content) and `interrupted` (the process died with the job in hand: a job in `planning`/`running` with no thread behind it reads as `interrupted`; check
again, nothing is imported twice). `progress` carries live counts while a step runs.

**Staging and privacy.** The staged file is plaintext mail, so it sits under `MAIL_STORE_DIR` in the person's own opaque folder (`<person dir>/import/<id>/`, mode 0700), under
the name `data.<type>`, and is deleted when the import is done. A job that nobody touches for `MAIL_IMPORT_TTL_H` (default 48) is swept with its file. A report, an error, a log
line and a response hold numbers and stable codes: no subject, address, label name, file name or path.

**The file mailbox.** A completed import makes a mailbox `file-<10 hex>` (registry: `<person dir>/file-mailboxes.json`, so a person's erasure takes it along). It is read only:

- `provider: "file"`, `kind: "file"`, `mode: "full"`, `copy_modes: ["full"]`, `send.available` and `write.available` false. No backend is ever built for it (`NullBackend`): sync,
  folders from a provider, writes, sends, backfill and the mail worker all skip it. `PATCH` of its mode or write/send settings is `409 mail.file_readonly`.
- Messages are read from the sealed copy (`keep_raw`, the default). An archive imported without it lists and searches but answers `404 mail.archive_only` for a body.
- The messages live in the container `import`. In the unified routes the all-accounts Inbox leaves archives out (years of old mail would bury today's); picking the archive
  (`account=file-…`), "all mail" (`container=` empty) and search show it. Its chip says `kind: "file"` (only an archive carries that key, so no other answer changed), and the
  coverage of a finished import is complete (`archive_done`).
- `DELETE /mailboxes/{id}/data` (typed name as confirmation) removes the archive and its entry. The imported file is not ours to touch.
- ERI Chat and the agents do not see it: the agent tools read `mailboxes.for_ctx`, which knows nothing of file mailboxes.

## Web client

Settings, "Import from a file" (`js/mail-app/import.js` pure state, markup and the chunk loop; `import-ui.js` the controller). The menu entry shows only when the server answers the
overview. Choosing a file sends it in 8 MiB pieces; a closed page leaves a job in `uploading` and "Choose the same file again" continues from the server's offset (a file of
another size is refused). The check shows counts only; "Import N messages" is the explicit confirmation (and a browser confirm); a running step shows progress and can be
stopped. The archive appears in the account bar and on every row with an "Archive" tag, and as its own read-only card in Accounts.

## Phone apps (contract only, nothing built on a phone yet)

The same routes; a phone app is a client of them and adds nothing on the server. What an app should do:

1. Ask `GET /v1/mail/import`. `404 import.disabled` (or `mail.disabled`) means hide the feature. Show the `limits`; refuse a `.pst`/`.ost` locally with the same words.
2. Pick a file with the system picker (a `content://` or security-scoped URL: never copy it into the app's storage, stream it). `POST /import/uploads` with its extension and byte size.
3. Send it with `PUT …/chunk?offset=N`, one chunk at a time, `chunk_bytes` each, over any network the person allowed (offer "Wi-Fi only", default on). On `409 import.bad_offset`
   continue from the returned `offset`; on a network error retry with a growing pause, then keep the job and show "Continue". The job id is the only thing to remember: after a
   restart ask `GET /import` and re-pick the same file (same size) to continue. A background transfer (Android WorkManager, iOS background `URLSession`) fits: each chunk is idempotent
   by offset.
4. `POST …/plan`, poll `GET …/uploads/{id}` every 1-2 s while `phase` is `planning`, then show `report` and ask for confirmation in the app's own screen. Never start without it.
5. `POST …/start` with the `confirm_token` of that exact job state; poll the same way; offer Stop (`…/cancel`). Hold no mail content: the answers carry none.
6. When `done`, refresh `GET /mailboxes`: the new `file-…` mailbox has `kind: "file"` and `provider: "file"`. Show it with its own "Archive" label, read only (no organise, no send, no
   sync indicator), outside the all-accounts Inbox unless picked. Use `GET /inbox?account=file-…` (or `/mailboxes/{id}/messages`) to list it.

Codes an app should word itself (the server's English is for logs): `import.pst_unsupported`, `import.bad_type`, `import.too_big`, `import.no_space`, `import.too_many`,
`import.busy`, `import.server_busy`, `import.confirm_required`, `import.not_planned`, `import.not_uploaded`, `import.bad_offset`, `import.chunk_too_big`, `import.not_found`,
`import.not_running`, `import.disabled`, `mail.file_readonly`, `mail.archive_only`.

## Next

1. A source in ERI Files (the person drops the mbox or Takeout in a Files folder and points the import at it) once brain-assist can read a person's Files folder: only the staging step changes.
2. Optional `.pst` reader, once the dependency question above is answered.
