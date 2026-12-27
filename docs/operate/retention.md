# Tiered retention: keep what ERI understood, expire the raw words

Contract: [SPEC §822](../brain-assist/spec/0822-tiered-retention-raw-data.md). In short: summaries, facts,
memories and graph entities are kept for good; raw call audio and transcripts, the verbatim text of voice-diary
entries, raw coding-session events (and, if a person asks, the server copy of SMS) are deleted automatically after
N days, **only once their summary exists**. Each person sets N per class in *Settings → Memory access → Raw data
retention* (default 90, calls 7, `0` = forever).

## What is covered, and the default of each class

| Class | What expires | Default | Kept | Where |
|---|---|---|---|---|
| `calls` | call audio and the raw transcript | **7 days** (`CALL_RECORDING_RETENTION_DAYS`, 0 = forever) | summary, commitments and dates in the contact's timeline, diary entry | brain-assist |
| `journal_audio` | the verbatim text of a voice-diary entry | 90 days | analysis, mood, themes, facts | eri-brain-api |
| `capture` | raw coding-session events | 90 days | session summary, lessons | eri-brain-api |
| `sms` | the server copy of text messages | **0 (never)** unless the person or `PHONE_SMS_RETENTION_DAYS` sets it | the phone keeps the originals | eri-brain-api |
| `feedback` | the question and answer copied into a «Not right» report | 180 days, after the diagnosis exists | verdict, ticket link | brain-assist |
| `supersession` | the journal lines that record a replaced fact (old values) | 365 days | the current facts | eri-brain-api |

**Contacts in the trash** are a separate rule (not a per-person class): a contact deleted from the address book only moves to the trash,
and with `PIM_TRASH_PURGE=on` the same nightly run forgets for good, after `PIM_TRASH_RETENTION_DAYS` (default 30, `0` = keep), every
contact that has been there longer. It follows the same `RETENTION_MODE` safety (counts until both containers say `live`) and is off by
default. What "forget" removes, and what it cannot reach, is in [retention and erasure](../privacy/retention-and-erasure.md).

Not covered by a class: chat history (`CHAT_HISTORY_RETENTION_DAYS`, optional), the trash (30 days), the messaging digest (14 days),
push registrations (180 days unused), proactive state (30 days). Memories, documents, mail cards, WhatsApp and Matrix content
have no automatic expiry: they go when the person deletes them or an administrator erases the person
([retention and erasure](../privacy/retention-and-erasure.md)).

**The default mode is `dry_run`**: with `RETENTION_MODE` unset, empty or misspelled the job only counts. Nothing expires until both
containers say `live`, so a fresh install keeps everything. Per-person days are in Settings, whatever the mode.

## Switching it on

1. `RETENTION_MODE=dry_run` (the default) in the env of **brain-assist and eri-brain-api**. The nightly job counts and
   deletes nothing. Add the host cron line `run-job.sh retention` (see `brain-assist/scripts/run-job.sh`).
2. Read the job outcome for a few days (`eligible`, `undistilled`: items waiting for their summary).
3. `RETENTION_MODE=live` on **both** containers. If only one says `live`, nothing is deleted.

## Keeping raw data out of the backups

* Files: exclude `ERI_RAW_DIR` (default `/data/raw` inside brain-assist; on the host the folder `raw/` of the
  brain-assist data volume), e.g. `restic backup … --exclude '/mnt/cache/appdata/brain-assist/data/raw'` (on the reference host; the old
  `…/data/calls-audio` exclude can stay for rows written before this feature).
* Postgres: `pg_dumpall` cannot exclude table data, so dump the mem0 database with its own `pg_dump … --exclude-table-data=capture_events --exclude-table-data=brain_phone_sms
  --exclude-table-data='raw_*'`. `scripts/backup-db.sh` already does. The verbatim text of a voice-diary entry lives in the memory row itself and stays
  in the dumps until its retention passes.
* Backups made before the feature, and before any deletion, still hold the raw data until they expire.
  Rewriting them (`restic rewrite`) is a decision of the owner; ERI never does it.

A new exporter of chats or recordings must write under `ERI_RAW_DIR` through `brain_core.rawpaths.raw_path()`
and be listed in `tests/test_raw_convention.py`.

## Operational windows (Settings > Retention, administrators)

Separate from the tiered per-person classes above, six **global** windows decide how long the server keeps its own working data:
`CHAT_HISTORY_RETENTION_DAYS` (0 = keep), `TRASH_RETENTION_DAYS`, `NOTIFY_INBOX_RETENTION_DAYS`, `NEWS_KEEP_DAYS`, `UNDO_LOG_RETENTION_D` and
`SHARE_MAX_EXPIRY_DAYS`. They are not per person. An administrator can set them in Settings; the variable wins and locks the field, then the saved
value, then the default; a change applies within two minutes. Shortening the chat history, trash or notification windows asks for a typed
confirmation because the next purge deletes what falls outside it. `RETENTION_MODE` (the destructive purge of the tiered classes) stays in the
environment and is shown read-only.
