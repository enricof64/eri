## 1019. Video-call recording: recorder backend, transcript, note, purge (2026-12-31, branch `feat/video-calls-recorder`)

Slice 2 of the video calls (design: `docs/dev/video-call-recording.md`). Everything is behind `VIDEO_CALLS_RECORDING_ENABLED` (default off) and a
call created with `recording: "host"`. This section is the server side that needs no media server; the part that joins the room is an interface
(§1019.2) with a fake in the tests and a checklist in the PR for the first run on a live server.

### 1019.1 Rules (owner decisions)

- Recording is done by a **hidden server participant**, started and stopped only by the **host's** button. Off by default.
- Guests are told while it records (room metadata `{"rec":true}`, on by default); only the host may hide the indicator, per call.
- The raw audio is kept `VIDEO_CALL_RECORDING_KEEP_DAYS` (default 7, 1 to 90) and then deleted; the text outlives it.

### 1019.2 The capture interface

- `tokens.recorder_jwt`: grant `roomJoin`, `canSubscribe`, **`hidden`**; no publishing, no data. Identity `rec_<recording id>`.
- `recorder.Capture` (the only code that talks to LiveKit): `join(url, token, e2ee_key, out_dir, on_died)`, `finish() -> [TrackFile]`, `abort()`.
  It writes short audio files per remote participant, cut at pauses (at most 120 s), each with its start offset. `recorder.install(factory)` makes
  `LiveKitRecorder` the backend; without it the button answers 503 `video.recorder_unavailable`.
- The E2EE key reaches `join` in memory, only for an encrypted call, and is never stored, logged or kept on the backend object.
- A capture that ends by itself calls `on_died`; the sweeper marks the row `failed` (`recorder_died`), and a recording nobody holds any more
  (process restart) is `failed` (`recorder_lost`). Both clear the indicator.

### 1019.3 Processing

`stopped` (with audio files) -> `processing` -> `done`, or back to `stopped` with `not_before` (5 min, 10, ...) and finally `failed` with an error CODE.
Per file: speech-to-text through the existing gateway (`calls.transcribe_file`); the speaker is the owner of the track (the name the guest typed,
else "Guest"), so there is no diarization. `pipeline.merge` orders lines by time and joins neighbours of one speaker within 8 s. The summary reuses
`calls.summarize` with the call prompt adapted to a video call. Outputs:

- a note in the host's Notes space, folder `VIDEO_CALL_NOTE_CATEGORY` (default `Calls`): summary, commitments, dates, follow-ups, timestamped transcript.
  A person whose notes are in an external account is skipped, not written to the wrong place;
- the contact's timeline entry (`calls._timeline_entry`, so it follows `PEOPLE_INGEST_CALLS`), when `contact_ref` ends in a number;
- silence makes no note (`error: "empty"`).

### 1019.4 Purge and privacy

`audio_purge_at` is set at start. The sweeper deletes the files, the recording's folder, and the names stored with the tracks; a call's row is never
deleted before its audio. Paths outside `VIDEO_CALL_RECORDING_DIR/<recording id>` are refused at registration and never deleted. Audit rows carry codes only.

### 1019.5 Not in this section

The live capture implementation and its container, the hidden-token and key-derivation checks on a running server, and the host button in the
native apps (the call page and the dashboard panel already have it).
