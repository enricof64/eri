## 822. Tiered retention: keep what was distilled, expire the raw words (2026-12-02, branch `feat/tiered-retention`)

ERI keeps what the local model **distilled** (summaries, action items, facts, memories, graph entities, Monica
notes) for good, and deletes the **raw verbatim data** after N days, N chosen per person and per class of data
(default 90, `0` = keep forever). Raw data also lives where a backup can skip it (§822.3). Not done on purpose:
no rewrite of existing backups (§822.4), no expiry of live Matrix/WhatsApp chats (ERI never stores them, §822.2),
no RAG/e-mail class (nothing raw is indexed today; §822.5 says what a future one must do).

### 822.1 Contract

**Classes** (`packages/brain_core/retention.py`, `CLASSES`):

| class | owner | raw (expires) | kept for good | the gate: «distilled» when |
|---|---|---|---|---|
| `calls` | brain-assist | audio file, transcript, after-call note text | summary, Monica activity, diary entry, facts (P7b) | summary exists and status `done`/`undone`; or nothing to distil (`empty`, `excluded`) |
| `journal_audio` | mem0-api | verbatim text + `raw_transcript` of a voice-diary entry | the entry with its summary/mood/themes/people, the distilled facts | `analysis.summary` exists |
| `capture` | mem0-api | `capture_events` (SPEC §810) | the session summary and the lessons | `capture_sessions.summarized_at` is set |
| `sms` | mem0-api | `brain_phone_sms` (server copy) | — (the phone keeps the originals) | n/a: default **0** (never), expires only if the person (or the legacy `PHONE_SMS_RETENTION_DAYS`) says so |

**Settings.** Per person, in `brain_settings` row `retention:<user_id>` = `{"days": {class: n}}` (0..3650).
`GET /v1/retention[?preview=true]` returns the caller's days per class and, with `preview`, counts only
(`eligible`, `undistilled`, `kept`); `PUT /v1/retention {class, days}` sets one (only for data the caller may
write: a shared account is set by whoever may write to it). Prefs are keyed by the `user_id` the data is stored
under; a work space's scope has its own row and is **not** mapped to the space owner (not implemented: until a
space scope's days are set, the default applies to it).
`PUT /v1/retention/keep {id, keep}` pins one diary entry; `PUT /v1/calls/{id}/keep` pins a call (a pinned item
is never purged). `GET /v1/calls/retention/preview` is the calls class's preview (brain-assist owns the data).

**Age is computed at purge time** from the item's own creation stamp and the CURRENT setting. There is no stored
`expires_at`: changing N applies retroactively (shorter: old items go the next night; longer: protects what is
still there, a purged item never comes back) and nothing needs a backfill or goes stale.

**Safety rules**, in this order, in the shared engine (`run_class`):
1. never an item younger than the retention; 2. never a pinned (`keep`) item; 3. **never an undistilled item**:
it is counted as `undistilled` in the report, never deleted, and (live) the adapter tries to distil it —
a failed call goes back in the queue, an old diary entry is re-analysed, an unsummarised coding session is
summarised — at most 5 model calls per class per run; 4. `RETENTION_MODE=off|dry_run|live`, default **dry_run**;
`live` needs the brain-assist job AND mem0-api to both say `live` (the most cautious wins).

**Lockstep.** `purge_layers(ref, [(layer, fn)])` deletes one item from every layer in order, **raw row last**;
a layer that raises stops the walk and the item is retried next night (every layer is idempotent), so an item is
never reported purged while a layer still holds a copy. Layers touched:
`calls`: audio file (a file that cannot be removed keeps the transcript), then the raw transcript, then the verbatim text of an after-call note (`note_text`, same window, only once the summary exists);
`journal_audio`: `mem_graph_cache` row (so the graph rebuilds from the summary text; **unverified**: whether
the Kuzu store drops a node that no cache row mentions any more), then ONE statement replaces the entry's
vector (embedded from the summary), `data` and `hash` and removes `raw_transcript` (mem0's own `update()` is not
used: it rebuilds the payload from the text alone and would drop `type`, `tags`, `analysis`, `date`); `capture`: events (and the session's byte/event counters);
`sms`: rows. The same `purge_layers` shape is what the contact-fact cascade deletion uses; a class that later
adds RAG chunks, the Markdown mirror or a tombstone appends those as layers (§822.5).

**Nightly job.** `run-job.sh retention` (host cron, brain-assist job `retention`): reads everybody's days from
mem0-api, runs `calls` itself and asks `POST /v1/internal/retention/run` (service token, nginx blocks it from the
web) for the rest. Batch-limited (`limit`, default 200 per person per class), idempotent. The outcome is
content-free: per class `eligible / purged / undistilled / retried / kept / failed`, layers touched and age
buckets (`<30d … >365d`), plus one audit log line per purge —
`retention-audit class=calls age=90-180d mode=live layers=audio_file=1,transcript=1` — with no text, id, number
or name. Un-distilled items are flagged in the outcome (`UNDISTILLED=n`), not silently kept.

**UI.** Impostazioni → Accessi alle memorie → «Conservazione dei dati grezzi»: one row per class
(«Tieni … per [90] giorni», 0 = per sempre), what is kept, a live count of what a purge would delete / is waiting
for its summary / is pinned, the mode note, and the backup note (§822.4).

**Legacy knobs, unified.** The coding-capture fixed 30-day purge (`capture.KEEP_DAYS`) keeps running until
`RETENTION_MODE=live` (so dry_run never lets raw events pile up against the quota) and then hands over to the job
(per person, summarised sessions only). `PHONE_SMS_RETENTION_DAYS` stays as the floor for people who never chose
(its per-batch trim is unchanged); a person's own value (including 0) wins in the nightly job.

### 822.2 What does not exist (verified in the code)

* **WhatsApp / Matrix**: `wa-bridge` keeps incoming messages in memory only until brain-assist confirms them;
  `matrix/monica_sync.py` reads text for one extraction call and drops it (SPEC §190); `messaging_digest` keeps a
  derived paraphrase for at most 14 days. Nothing raw is persisted, so there is no class. The private `wa-analisi`
  pipeline lives outside this repository.
* **E-mail bodies and any RAG document with a raw chat source**: not indexed today; no class.
* A per-item pin for coding sessions and SMS: not added (no column; a migration for little value).

### 822.3 Backups and the `raw/` convention

**What is in a backup**: distilled facts, summaries, memories (including the diary entries, whose text is the
summary after N days), Monica notes, the graph, the coding-session summaries and lessons. **What is not**:
call audio, call transcripts, exported chat archives kept for processing, raw coding events, SMS copies.

* **Files.** Everything raw is written under one directory, `ERI_RAW_DIR` (default `/data/raw`,
  `brain_core/rawpaths.py`): `raw/calls-audio/`, `raw/calls-raw.sqlite` (the transcripts, each row carries the owner id so an erasure finds it; the nightly job also removes transcripts whose call no longer exists, a SEPARATE sqlite file:
  `calls.sqlite` keeps summaries only, and its old transcripts are moved out and VACUUMed on first start),
  `raw/onboarding-import.sqlite` (an imported chat export, deleted after 7 days). One restic exclude covers it.
  `tests/test_raw_convention.py` fails if a known exporter's default path is outside `/data/raw`, if a module
  that declares `RAW-EXPORT` does not use `rawpaths`, or if a raw writer hard-codes another `/data` path.
  **A new exporter must take its path from `rawpaths.raw_path()` and be added to `KNOWN_RAW_WRITERS`.**
* **Postgres.** Raw text that has its own table is excluded from the dumps by table data:
  `pg_dump --exclude-table-data=capture_events --exclude-table-data=brain_phone_sms --exclude-table-data='raw_*'`
  (schema is still dumped; `raw_*` is the reserved prefix for any future raw table). **Not separable:** the
  verbatim text of a voice-diary entry lives in the `mem0_memories` row of the entry itself, so it is in the dumps
  until its retention passes (default 90 days) and the row becomes the summary.

### 822.4 What is not rewritten

Old restic snapshots and old DB dumps made before this feature **still contain** the raw data until they age
out. Rewriting them (`restic rewrite --exclude`, re-dumping) is a separate, explicit decision of the owner, never
done by ERI. Deleting from the live system does not touch backups, and the UI says so.

### 822.5 For a future raw class (e-mail, chat export into RAG)

Add a `ClassSpec`, an adapter, and layers in this order: derived layers first (RAG chunks and embeddings in
`eri_rag`, `doc_graph_cache`, the Markdown mirror file under `markdown/<source>/`, then a tombstone so ingest
does not recreate it), the raw row last; define «distilled» as a record that exists (`distill_candidates` done
or memories with `source_doc_id`); store raw text in a `raw_*` table or under `/data/raw`.

### 822.6 Tests and what is verified

`packages/brain_core/test_retention.py` (policy, engine, gate, keep, lockstep, retroactivity, audit),
`mem0-api/tests/test_retention.py` (journal/capture/sms adapters, routes, the two-sided live switch),
`brain-assist/tests/test_retention_calls.py` (separate raw store, legacy migration + VACUUM, purge layers, gate,
job), `tests/test_raw_convention.py`, `mem0-dashboard/tests/retention-model.test.mjs`. The SQL runs against a
fake cursor (no Postgres in CI): the statements and their order are tested, **not executed on a real database**.
