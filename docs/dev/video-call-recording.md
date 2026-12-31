# Video-call recording: design, data model, and what is shipped

Status: **host-side API, data model, recorder backend, transcription/merge, note, CRM entry and audio purge are in the repo (SPEC §1019); the live capture (the part that joins the room) and its container are still to do.** Written 2026-12-28. Off by default (`VIDEO_CALLS_RECORDING_ENABLED`). Invented names only.

## The owner's decision

Recording is done by a **hidden server-side recorder participant**, started by a button that **only the host** presses during the call. It is off by default, the guests are shown an indicator while it records, and only the host may turn the indicator off, per call.

## Shipped in this change

| Piece | Where |
|---|---|
| The call's permission: `recording: "off"\|"host"` at creation (a call created with `"off"` can never be recorded) | `POST /v1/calls/video` |
| The host's button as API: `POST /v1/calls/video/{id}/recording {action: "start"\|"stop", e2ee_key?, indicator?}` | `video_calls/routes.py`, `service.recording` |
| The same button on the host's call page (host link only) and in the dashboard's Video calls panel (shown for a call made with `recording: host`, and it needs the key of a link made in the same tab) | `POST /c/api/recording`, `guest.js` |
| State rows: `video_recordings(id, call_id, state, started, stopped, audio_purge_at, tracks)`; states `recording -> stopped -> processing -> done\|failed` | `video_calls/store.py` |
| The indicator: room metadata `{"rec": true}` set through the room API; the page listens to it. Guests are told by default; `indicator: false` (host only) hides it | `service._room_metadata`, `guest.js` |
| The recorder interface (`start(call, recording_id, e2ee_key)`, `stop(recording_id)`) and the honest default: no backend, so the button answers **503 `video.recorder_unavailable`** and nothing is ever shown as recording that is not | `video_calls/recorder.py` |
| `VIDEO_CALL_RECORDING_KEEP_DAYS` (default 7) and `audio_purge_at` written at start | `settings.py`, `service.py` |

## The spike: how does a hidden participant join, and can it decrypt?

Checked against the SDK documentation, not run:

- **Hidden.** LiveKit's access-token video grant has a `hidden` field: "participant is not visible to other participants (useful when making bots)" (python-sdks `VideoGrants`). A separate deprecated `recorder` flag exists; use `hidden`. So the recorder's token is `{roomJoin, room, canSubscribe: true, canPublish: false, hidden: true}`. Not yet verified against a running server: the first slice-2 test must join with it and confirm the room's participant count and the guests' view do not change.
- **E2EE in a server SDK.** The Python RTC SDK (`livekit-rtc`) ships an end-to-end-encryption example (`examples/e2ee.py`), so decryption in a headless participant is supported. **Not verified:** that its key derivation matches the browser's. The browser page uses `ExternalE2EEKeyProvider.setKey(passphrase)`, which derives the key with PBKDF2 (documented as "recommended for maximum compatibility across SDKs"). Slice 2 must first prove, with two real participants, that the SDK's shared-key option given the same passphrase decrypts what a browser published. If it does not match:
- **Fallback.** A headless browser participant (the same call page, run in a container with a hidden token, taking the key as an argument) and recording the remote audio tracks from the page with `MediaRecorder` or an `AudioWorklet`. Heavier (a Chromium in the recorder image) but uses exactly the code and key derivation the guests use.
- **The key.** The server never has it. At **start** the host's own client sends it in the request (`e2ee_key`); it goes to the recorder in memory and is dropped; it is not stored or logged. This is the one deliberate exception to "the key goes to no server", it is the host's own server, and it happens only when the host presses record. A call without end-to-end encryption needs no key.

## Pipeline (slice 2) and what it reuses

```
host presses record -> recorder joins hidden (token + key) -> one audio file per remote track, with its start offset
  -> stop -> per-track transcription (Whisper through the existing gateway, calls.transcribe_file) -> merge the segments by time
  -> summary / decisions / actions (calls.summarize, call_notes) -> CRM call entry on contact_ref (calls._timeline_entry)
  -> a note in the Notes space, folder "Calls" (notes, not the wiki) -> raw audio purged after VIDEO_CALL_RECORDING_KEEP_DAYS
```

- Per-track audio means **no diarization**: a track belongs to one participant (its LiveKit identity, mapped to the name the guest typed). Speaker profiles are needed only for mixed audio (the phone recorder), which this path never produces.
- Reuse, do not rewrite: the upload, queue, retry, retention classes and the CRM timeline write of `brain-assist/assist/calls.py` and `call_notes.py` (see [call-recording-pipeline.md](call-recording-pipeline.md)). The recorder hands each track's file to the same queue with `source: "video"` and the call's `contact_ref`; the merge by time is the only new function.
- Audio retention: `audio_purge_at` (start + `VIDEO_CALL_RECORDING_KEEP_DAYS`). The transcript follows the `calls` retention class.
- Consent: the indicator is the notice. A host who turns it off informs people himself (owner decision); the audit row `recording_start` records that it happened, with no names.

## Slice 2: what is done and what is left

Done in the repo (SPEC §1019, tests in `brain-assist/tests/test_video_recording.py`, all against a fake capture):

- hidden recorder token (`tokens.recorder_jwt`), `recorder.Capture` interface, `LiveKitRecorder` backend, `recorder.install`;
- stop and crash handling (a dead or lost recorder moves the row to `failed` and clears the indicator);
- per-file transcription, merge by time, summary, the "Calls" note in the Notes space, the contact's timeline entry;
- the sweeper: retry with backoff, audio purge at `audio_purge_at`, purge before a call's row is deleted.

Left (needs a running media server, so not done here), as a checklist:

1. Hidden token on a live server: join with it, confirm the participant count and the guests' view do not change.
2. SDK decryption: two real participants, the SDK's shared-key option with the same passphrase decrypts what a browser published. If not, the headless-browser capture (see above).
3. The capture implementation (cut at pauses, offsets, `on_died`) and the recorder container (own `video` network, no other access, resource limits, the recording volume), calling `recorder.install` at start.
4. A first end-to-end run: two guests, press record, stop, check the note, the contact entry and, after the keep days, the purge.
5. The host button in the native apps.
