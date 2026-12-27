# Call recording: the path from the phone to the CRM timeline, and what is still open

Verified 2026-12-27 by reading the code at `origin/main`. Invented names only (Nova).

## Path

| Stage | Status | Where |
|---|---|---|
| Record on the phone (manual button, experimental, through Shizuku) | EXISTS | `apps/brain-android/app-phone/.../recording/CallRecorderService.kt`, `core/phone/.../domain/Recording.kt` |
| Setting auto / manual (`AutoRecordMode` off / chosen / all; off by default) | EXISTS | `core/phone/.../domain/Readiness.kt`, Settings → Recording |
| Upload (`POST /v1/calls`, idempotent by file name; retried by WorkManager; a failed upload stays on the phone) | EXISTS | `androidApp/.../calls/CallsWork.kt`, `brain-assist/assist/calls.py` `upload_call` |
| Storage and permissions (audio under `ERI_RAW_DIR/calls-audio`, transcript in a separate raw sqlite, both outside the backups; calls are private to the uploader) | EXISTS | `calls.py` `_cfg`, SPEC §822.3 |
| Retention days (per person, class `calls`; **default now 7**, `CALL_RECORDING_RETENTION_DAYS`, 0 = forever) | EXISTS (default changed here) | `packages/brain_core/retention.py` |
| Transcription (whisper through the gateway, chunks for long audio, 3 retries with back-off) | EXISTS | `calls.py` `transcribe_file`, `run_call` |
| Extraction (summary, commitments, dates, amounts, follow-ups, proposed tasks, one `fact` for notes) | EXISTS | `calls.py` `summarize`, `call_notes.py` |
| Write to the CRM timeline of the person (contact activity + diary entry) | EXISTS for recordings | `calls.py` `run_call` step 4 |
| One entry per call (and after-call note) on the people timeline (`call_note` row, kind `call`, idempotent by call id; removed by the undo) | EXISTS, off (`PEOPLE_INGEST_CALLS` on brain-assist and eri-brain-api) | `calls.py` `_timeline_entry`, `eri-brain-api/brain_api/people_ingest.py` `call_entry` |
| Notes' durable fact into the CRM through the contacts-facts policy (tombstones, dedup) | MISSING | `call_notes.load_sink()` finds no `assist/contacts_facts.py`, so `facts_status` stays `held` |
| Deletion of audio and transcript after the window | EXISTS, **dry_run until `RETENTION_MODE=live` on both containers** | `assist/retention_calls.py`, nightly `run-job.sh retention` |
| Failure and retry (queue, 3 attempts, `failed` notice; an old failed call is re-queued by the job instead of being purged) | EXISTS | `calls.py`, `retention_calls.py` `retry_distill` |
| Consent notice | PARTIAL: the settings text says to tell the other person; no in-call notice, no per-contact consent flag | `phone_strings.xml` `rec_body` |

## Gaps left open (decisions, not code)

1. **Audio kept for the window.** `CALLS_KEEP_AUDIO` defaults to off: the audio file is deleted right after the
   transcript exists, and only the transcript waits for the retention job. If the owner wants the audio itself
   to stay 7 days (to listen again), set `CALLS_KEEP_AUDIO=1`; the job then removes it at day 8.
2. **Retention is `dry_run` by default.** Nothing is deleted until `RETENTION_MODE=live` on brain-assist and
   eri-brain-api. With live and the new default, existing calls older than 7 days lose their audio and raw
   transcript on the next night (only those already summarised).
3. **Facts as CRM interactions.** Recordings land as a contact activity (`/v1/crm/activities`) and, with
   `PEOPLE_INGEST_CALLS=on` on brain-assist and eri-brain-api (plus `CRM_BACKEND=pim` and the service's
   `pim.interactions` switch), as ONE interaction of the people timeline per call: kind `call`, source `call_note`,
   the call's short summary as text, its commitments, dates and follow-ups as description (cleaned, 300 characters,
   no amounts, never the transcript), `external_ref` a hash of the call id so a retry writes nothing twice. The undo of
   a call removes the entry; deleting the call from the history does not (like Monica). A call with a fallback summary
   (the model failed) or with no matched contact writes nothing. Commitments are not proposed from here (C3 owns them).
4. **Contacts-facts sink** (item above): until it exists a note's fact stays on the call row, and the call row
   itself is not expired, so the fact is never lost; but it never reaches the CRM.
5. **Consent.** Before automatic recording is enabled: a short spoken or on-screen notice policy and a
   per-contact "never record" flag (the `chiamate-escluse` tag already blocks transcription server-side).
