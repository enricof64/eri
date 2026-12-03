## 821. After-call note: three ways to leave it, one landing place, offline outbox, no more freeze (2026-12-02, branch `postcall-popup`)

«Dopo la chiamata» (§189.6, §189.32) is the sheet ERI Telefono shows when a call that connected ends. It used to offer ONE
text field and three unrelated destinations (a memory, a task, a Monica contact note) that the person had to choose between,
none of them tied to the call, and it waited for the network to save. This section replaces it with one note that lands in one
consistent place, left in the way that suits the moment, saved offline-first, and it removes the freeze that opened the sheet.

Not done, on purpose: no new speech engine (dictation is the shared `ServerDictation` of §91/§445, the server's own STT, never the
phone's recogniser); no change to the recording pipeline of §189.8/P7b; no expiry job (the tiered-retention work marks and
expires, this section only classifies the item, §821.4); iOS has no call popup (no CallKit UI to hook), so only the pure part in
`core/phone` is shared and nothing is wired there.

### 821.1 Where a note landed before, and where it lands now

Before (measured from `PhoneViewModel.afterCall`, removed here): the person picked ONE of `REMEMBER` (mem0 memory tagged
`telefonata`, `eri-telefono`, no link to the call or the contact), `TASK` (a task) or `CONTACT_NOTE` (a Monica contact note, offered
only if the phone had already fetched the caller card). Nothing was attached to the call record; offline it was lost («Not saved:
ERI cannot be reached»).

Now, one note → `POST /v1/calls/notes` (§821.2) → the same queue as a recording (`calls.run_call`, §P7b):

| What | Where | Kept when the raw material expires |
|---|---|---|
| the verbatim text (typed / dictated) or the transcript of the voice note | the call record (`calls.transcript`), class `call_note` | no |
| the audio of a voice note | `calls-audio`, deleted right after transcription unless `CALLS_KEEP_AUDIO=1`, class `call_note` | no |
| the summary (commitments, dates, amounts, follow-ups, proposed tasks) | the call record, shown in the call history | yes |
| a Monica activity «Nota sulla telefonata» on the contact matched BY PHONE NUMBER through the phone index (last 9 digits), if any | Monica | yes |
| a diary entry tagged `chiamata`, `nota-chiamata` | the Brain | yes |
| ONE distilled fact | the call record (`calls.fact`) and, through the contacts-facts sink, Monica (§821.3) | yes |
| the task an outcome chip proposes | the summary's `tasks` (the app offers «create task», as for any call) | yes |

A number that matches no contact still gets the call record, the summary and the diary entry; there is nobody to attach the activity
or the fact to. A contact tagged as excluded (`chiamate-escluse`, `privato`) is not processed and the text is wiped. «Undo»
(`POST /v1/calls/{id}/undo`) removes the activity and the diary entry as for a recording; it does not retract a published fact (the
sink owns that, §821.3).

### 821.2 The endpoint

`POST /v1/calls/notes` — JSON `{client_id, number, direction, started_at, duration_s?, mode, outcome?, text}` or multipart with an
audio `file` and the same fields. `client_id` (8-64 chars) is the phone's own id: the note's file name is `note-<client_id>.<ext>`
and `UNIQUE(user_id, filename)` makes a repeat answer **200 `duplicate`** without changing anything (202 the first time). `mode` is
`typed | dictated | audio` (informative); `outcome` is `callback | send_document | set_appointment | none`. Errors: 422
`calls.client_id | note_empty | direction | timestamp | empty`, 413 `calls.too_large` (8000 chars of text; `CALLS_MAX_BYTES` of audio).
`GET /v1/calls` and `GET /v1/calls/{id}` return the note with `kind: "note"`, `note_mode`, `outcome`, `retention`, `facts_status`
next to the existing fields; `status` runs `queued → processing → done` (the apps word `queued/processing` as «in elaborazione»).
Schema migration: the new columns are added to an existing `calls.sqlite` on first open.

### 821.3 The distilled fact (policy interface; the contacts-facts work is another PR)

The note prompt asks the local model for ONE neutral sentence about the other person, worded as what the note SAYS. `call_notes.build_fact`
keeps the first sentence, attributes it («<owner>'s note on the call of <day> with <name>: …»), adds tags `sensibile` plus `salute` /
`legale` / `famiglia` when the text touches them, and DROPS the fact whole (never rewrites it) if it contains a card number (Luhn), an
IBAN or a password / PIN / access-code sentence. Publication goes through `call_notes.FactSink.publish(user_id, contact_id, fact)`,
resolved at call time from `assist.contacts_facts.SINK` when that module exists. **Until it exists the fact is HELD**
(`facts_status: held`, JSON in `calls.fact`): writing to Monica without the sink's tombstone check would resurrect what the owner
deleted. The sink owns tombstones, deduplication and retraction; it returns `published` or `skipped`. When the contacts-facts PR
lands, its module only has to export `SINK`; `held` facts are published by its own backfill (the rows are selectable by
`facts_status = 'held'`). Not integrated here because that PR is not merged.

### 821.4 Retention class

Every row carries `retention: {class, raw, kept}`: `call_note` for a note, `call_recording` for a recording; `raw: "audio+transcript"`
expires under the tiered policy, `kept: "summary+facts"` does not. This section only exposes and marks; the expiry job reads the
class.

### 821.5 The popup (ERI Telefono, `core/phone` + `app-phone`)

- **Three inputs, a segmented control, one at a time** (`NoteMode`, `PostCall.reduce`, pure and tested): *Type*; *Dictate* — the field
  filled by `ServerDictation` (live socket `/v1/app/transcribe/ws`, one-shot POST as the fallback), the partial words shown muted under
  the field and the final text appended to it, editable before Save, Save disabled while the microphone or the transcription runs;
  *Voice note* — an AAC/M4A of 16 kHz mono recorded after the call, a level meter and a clock, a recording under 0.8 s is a mistap.
  Leaving a mode keeps the text and a kept recording; the segments are disabled while recording.
- **Where it goes**, said before anything is typed: «Note on the call with X · goes to the Brain and to the Monica contact» (contact known),
  «… goes to the Brain (and to a Monica contact if the number matches one)» (not known / offline), «… checking where it goes…» while the
  lookup (started at the first ring) is pending. The popup is usable immediately; only this line waits.
- **Chips**: *Call back*, *Send a document*, *Set an appointment*, *No action*. The first three also propose a task (the note's
  `outcome` becomes the first entry of the summary's `tasks`, the existing «create task» path); alone, a chip is a whole note
  («Follow-up: call back.»). *No action* alone saves nothing. Tapping a chip again clears it.
- **One hand**: the sheet is bottom-anchored, every target is ≥ 48 dp (segments 48, chips 48, record 72, buttons 56), chips wrap,
  Save is the widest control on the bottom edge with «Not now» beside it. «Not now» (or swiping the sheet away) marks the call handled
  (§189.32 ledger) and nothing ever brings it back or notifies about it.
- **Offline-first outbox** (`NoteOutbox`, pure; `NoteOutboxStore`, `NoteUploader`, `NoteUploadWorker`): Save writes the note (and its
  audio file) to `filesDir/postcall-notes` and returns at once; WorkManager (network constraint, exponential back-off) uploads. No
  duplicates: the phone's `client_id`, the server's 200 `duplicate`, and a double tap on Save (same call + same content within 60 s) is
  one item. Back-off 30 s doubling to 1 h; a refusal the server will always repeat (400/413/415/422) stops the item («Not sent»),
  anything else (network, 401, 5xx) retries up to 40 times. Sent items are kept a day, their audio is deleted at once. On process start
  anything pending is rescheduled.
- **«In elaborazione»**: the contact page (§189.33) lists the notes for that number as «Waiting for the network» → «Processing» → «Saved
  in the Brain» (the server's own status, asked for the sent ones); the Brain app's call history shows the note (`Note on the call`) with
  the same `queued/processing/done` tag and its summary.
- **Permission**: ERI Telefono now declares `RECORD_AUDIO`, asked the first time Dictate or Voice note is tapped; refused, the person can
  still type.

### 821.6 The freeze after hang-up: root cause and fix

Reported: «often when I finish the call the screen after it freezes a bit». Found by reading the path from `EriInCallService.onCallRemoved`
to the sheet; not profiled on a device (none available, §821.7).

**Root cause (evidence in the code).** `InCallActivity` waits `CallModel.endDelayMs(endCode)` before showing the sheet: 200 ms for a
local hang-up, 2 s remote/error, **5 s for anything else, including «no code»**. `endCode` started at −1 and was set only from a
`DISCONNECTED` snapshot of `CallsRegistry.ui` seen by `LaunchedEffect(calls)`. Telecom delivers `onStateChanged(DISCONNECTED)` and
`onCallRemoved` back to back; the `StateFlow` conflates and Compose reads one value per frame, so whenever both land in the same frame the
screen never sees the disconnected call, `endCode` stays −1 and the person looks at the static «call ended» backdrop for **5 s** before
the sheet opens — «often», not always, exactly the reported pattern. The 5 s bucket is meant for «busy / rejected» where the cause must be
read; a call that CONNECTED (the only one that gets a sheet) never needs it.

**Fixes.** (1) `CallsRegistry.lastEndCode` reads the cause from the `Call` itself as it is removed, so it is never lost to conflation;
(2) `PostCall.sheetDelayMs`: a connected call waits 150 ms (local) / 400 ms (anything else, unknown included), an unconnected call keeps
the old reading time; (3) the once-per-call ledger (SharedPreferences) is read on `Dispatchers.IO`, not in the effect on the main thread;
(4) the dictation session and the recorder are built on first use, not when the sheet opens; (5) the popup no longer needs the network
or the contact lookup to appear (the lookup only fills the «where it goes» line); (6) `CallStateReceiver` (the ERI Brain overlay for a
third-party dialer) handled PHONE_STATE on the main thread — settings, a binder call to Telecom for the default dialer, WorkManager
initialisation on IDLE in a possibly fresh process — it now runs under `goAsync` on a worker thread, `handle` is synchronized, and the
second IDLE broadcast of one hang-up inside 1.5 s is ignored.

Ruled out by reading: the recorder's Shizuku calls at call end (`stop`, `setPaused`, `stopMeter` are `oneway` AIDL), the missed-call
receiver (already `goAsync` + thread), the notification build (no bitmap work), `afterCalls.mark` (async `apply`), the caller-index
lookup (that is the third-party-dialer overlay at ring time, `CallerCard.showOnMain`, which reads and parses the index JSON on the main
thread the first time in a process: noted, not changed here).

### 821.7 Tests and what is verified

- brain-assist `tests/test_call_notes.py` (13 functions): secrets (Luhn card, IBAN, password), tags, one-sentence attributed fact, dropped
  fact, chip → task, retention class, idempotent intake (200 `duplicate`, per-account), validation, audio multipart, text note end to end
  with the fact held, the fact through a sink when the module exists, a secret never published, audio note transcribed, excluded contact
  keeps no text, legacy database migrated. `tests/test_calls.py` still passes.
- `core/phone` `PostCallNoteTest`: the state machine (typed, live dictation, audio, chips, skip is final, late events ignored), the
  sheet delay (a connected call never waits 5 s), the outbox (idempotent enqueue, double tap, back-off, permanent refusal, sent/prune,
  matching a number across formats). `core/assist` `CallsApiTest`: the note upload is multipart with its client id and the note fields
  decode. `androidApp` `IdleDebounceTest`: the IDLE echo window.
- NOT verified on a device (none available here): the real size of the freeze before/after (the 5 s is arithmetic from the code, the other
  items are not measured), dictation and recording on the phone (microphone, permission flow, the live socket), WorkManager running on a
  real network change, the sheet's look and the 48 dp targets on a small screen, the cold first composition of the sheet. Macrobenchmark-style
  check to run on the phone: from `onCallRemoved` to the first frame with the sheet, N = 20 hang-ups, remote and local.
