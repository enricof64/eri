# Tiered retention: keep what ERI understood, expire the raw words

Contract: [SPEC §822](../brain-assist/spec/0822-tiered-retention-raw-data.md). In short: summaries, facts,
memories and graph entities are kept for good; raw call audio and transcripts, the verbatim text of voice-diary
entries, raw coding-session events (and, if a person asks, the server copy of SMS) are deleted automatically after
N days, **only once their summary exists**. Each person sets N per class in *Settings → Memory access → Raw data
retention* (default 90, `0` = forever).

## Switching it on

1. `RETENTION_MODE=dry_run` (the default) in the env of **brain-assist and mem0-api**. The nightly job counts and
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
