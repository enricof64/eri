## 496. ERI Messaggi: a voice note keeps the screen on and is never lost to an interruption (2026-11-24, branch `fix/voice-recording-keep-alive`)

Report from real use: while recording a voice note the screen went to standby and the recording was lost. The same happened on rotation.
Rule now: **audio is deleted only when the person taps Discard.** Everything else (standby, background, a call, lost audio focus, headset change,
a recorder error, rotation, the process being killed) keeps what was recorded as a draft that can be resumed, listened to, sent or discarded.

### 496.1 Why it was lost (found by reading the code, not guessed)

`ConversationScreen` held the `VoiceRecorder` in `remember { }` and called `recorder.cancel()` in `onDispose`. `MainActivity` declares no `configChanges`,
so a rotation recreates the activity, disposes the composition and **cancelled the recording**. The `MediaRecorder` also lived in the UI process
state only: no foreground service, so with the screen off or the app in the background Android may cut the microphone (since Android 11 a background
app has no microphone). The staged note was also deleted in `ConversationViewModel.onCleared` and lived in the OS cache, which can be emptied.

### 496.2 Contract

- **Screen on.** `keepScreenOnFor(capturingHere, hasStagedNote)`: the window flag (`View.keepScreenOn`, restored in `onDispose`) is on while recording (also paused)
  and while the finished/interrupted draft waits for Send or Discard. It is not a wake lock for the screen: nothing to leak, it dies with the view.
- **Where the recorder lives.** `VoiceCaptureController` (process-level, owned by `MessaggiContainer`) wraps `VoiceCaptureSession` (pure Kotlin, unit-tested).
  The composable only reads `state` and sends commands, so rotation, recreation or leaving the chat do not touch the recording. A recording belongs to one room
  (`VoiceCaptureState.roomId`); another room's panel does not show it.
- **Background.** While a recording is open the controller starts `VoiceRecordingService`, a foreground service of type `microphone`
  (`FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MICROPHONE`, install-time, no prompt), and a partial wake lock (15 minutes, renewed by the checkpoint tick).
  The service owns no recorder: it is the thing that makes the OS keep the process and the microphone. Notification: channel `voice_recording_v1`,
  importance LOW, no sound, «Registrazione vocale in corso», actions Pausa/Riprendi and Fine. It exists only while recording and is stopped as soon as the
  session goes idle. **Chosen over** a bound service or a `Foreground`-less `MediaRecorder`: the first adds a connection to manage for nothing,
  the second is exactly what Android 11+ forbids in the background. **Notification permission (Android 13+)** is not needed to record: if denied the service
  still runs and keeps the microphone legal; only the notification is not shown. If the OS refuses to start the service the recording continues without it.
- **Interruptions.** The sources: audio focus lost (`AUDIOFOCUS_LOSS`, `AUDIOFOCUS_LOSS_TRANSIENT`: a call, another app), `ACTION_AUDIO_BECOMING_NOISY`
  (headset/Bluetooth gone), `MediaRecorder` `onError` and the max-duration/size info, a `resume()` the recorder refuses. Each calls `VoiceCaptureSession.interrupt()`:
  the open segment is **closed, not discarded** (it goes through `OggOpusRemux` like any recording, and a file the recorder left half-written is salvaged up to its
  last complete page, `remuxSalvaging`), appended to what was already recorded, saved as a draft flagged `interrupted`, and the session goes idle.
  `AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK` (a navigation voice, a notification sound) is ignored on purpose.
- **Segments, not `MediaRecorder.pause()`, for interruptions.** A recorder that lost the microphone often cannot be resumed or even stopped cleanly; closing the
  file and starting a fresh recorder works the same in every case, including after a process death. Resume therefore opens a **new segment** and
  `OggOpusRemux.concat` joins it to the base: the base's two header pages stay, the second file's headers are dropped, serial and page numbers continue,
  granules/CRC/end-of-stream are recomputed. The seam can carry a few tens of ms of encoder start-up; it is not trimmed. The user's own Pause button still
  uses `MediaRecorder.pause()/resume()` in place, as before.
- **UI.** An interrupted draft replaces the composer with the existing review row (listen, Send, Discard) plus the line «Registrazione in pausa e salvata…»
  and a microphone button **Riprendi** that continues recording on top of it (asks `RECORD_AUDIO` again if it was revoked). Discard asks for confirmation from 2 s
  of audio, as before (§430.2), also while resumed.
- **Persistence.** Audio files live in `filesDir/voice-drafts/` (not the OS cache), with one `draft-<room>.properties` per conversation
  (`VoiceDraftStore`: file, duration, interrupted). While a segment is open the controller writes a checkpoint every 3 s (base + live file + duration). When a
  conversation is opened `ConversationViewModel` runs `recover(room)` (salvage the half-written live segment, join it to the base, keep it as an interrupted draft),
  then shows the pending draft with its duration; it also shows one that appears while the chat is open (Fine from the notification, or an interruption).
  The draft record goes away only after a successful send or after Discard. `ConversationViewModel.onCleared` no longer deletes a staged note.
- **Rotation.** Verified by reading, not on a device: `MainActivity` has no `configChanges`, the activity is recreated, the recorder is in the controller, the staged note
  is in the `ViewModel` (retained) and on disk, `keepScreenOn` is re-applied by the new composition. No `configChanges` was added: it would hide the problem for rotation
  only and not for the other causes.

### 496.3 Tests and what is verified

JVM (`VoiceCaptureSessionTest`, `OggOpusRemuxTest`, `VoiceNoteStagingResumeTest`, with a fake `SegmentRecorder`): recording → paused → resumed; interruption keeps the
audio and flags the draft; the recorder stopping by itself; resume after an interruption joins the segments and sums the duration; repeated interruptions;
a too-short resumed segment keeps the base; a failed join deletes nothing; a too-short first tap is no draft; Discard is the only deleting path; draft per room;
recovery after a killed process (checkpoint, with and without a base, with an unsalvageable segment); the screen-on rule; `concat` and `remuxSalvaging` on hand-built OGG fixtures.

**Not verified (no JDK and no device on the server; the CI only compiles and runs the JVM tests):** the real `MediaRecorder` error/info callbacks on an interrupted
microphone; that `MediaRecorder` flushes OGG pages to disk often enough for the killed-process recovery to find audio (if it buffers, a killed process loses the last
seconds, and a file with no complete header pages cannot be salvaged); audio-focus behaviour with a real call, Bluetooth and navigation apps; the service and the wake
lock under battery savers of Samsung, Xiaomi, Huawei, OnePlus (they may still kill a foreground service; the draft then comes back through recovery); the notification
with `POST_NOTIFICATIONS` denied; the audible seam of a joined note; WhatsApp accepting a joined file (the joined file goes through the same remux as any note).
