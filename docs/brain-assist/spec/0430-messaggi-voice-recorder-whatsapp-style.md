## 430. ERI Messaggi: WhatsApp-style voice recorder with discard, pause and resume (2026-11-22, branch `feat/msg-voice-whatsapp`)

Android app `app-messaggi` only. No server or wire change. Builds on §196 (voice notes, staging), §320 (proximity pause), §322 (summarise controls) and §411 (chat colours, voice bubbles).

Found: while recording there was no way to throw the note away. The row showed «+», a red dot with the timer, a pause icon and a stop button; the only exits were stop (which staged the note) and then «Elimina» in the review row.

### 430.1 Recording panel
While recording, the whole composer row is replaced by one panel (the «INVIA CON» line above it stays):
- **Top line:** a red dot, the elapsed **active** time (paused time never counts) and the live level bars (`LevelHistory`, the last 28 samples of `MediaRecorder.getMaxAmplitude()`, same 120 ms poll as before).
- **Bottom row:** a round, red-tinted **trash** button on the left; a wide pill in the middle, icon pause + «Pausa»; a round green **send** button on the right.
- **Send** does exactly what stop did: `stopAndFinish()` and stage the note (`VoiceNoteStaging`), where the review row still lets the owner listen, discard or send. A note shorter than 400 ms is dropped with the existing «too short» message.
- **Paused:** the timer and bars freeze (bars greyed), the pill turns light green with a mic icon and «Riprendi»; trash and send stay.
- Not done, on purpose: listening back **while paused**. The encoder's file is not finalised until it stops, so there is nothing reliable to play; listening happens in the review row right after send.
- Unchanged: proximity pause (§320), follow-the-headphones (§196), staging, the summarise controls (§322), the pastel chat colours (§411). The panel itself uses fixed greens (send `#1B8A4B`, paused pill `#D6F0DD` with `#14532D` text) because the design system has no green token.

### 430.2 Discard
- Under **2 s** of active time the trash button discards at once. From 2 s on it asks first («Eliminare questa registrazione?», with the duration), and the recording is **paused while the question is open**; «Continua a registrare» resumes it, «Elimina» discards.
- Discard = `VoiceRecorder.cancel()`: stop (a throw on a near-empty file is swallowed), **release the recorder** (the microphone is freed), **delete the temp file**, reset the elapsed-time bookkeeping (`ActiveTimeAccumulator.reset()`), then the screen clears the level history. It works from the paused state too. Leaving the screen mid-recording runs the same `cancel()` (unchanged `DisposableEffect`).

### 430.3 Errors (what failed, probable cause, one action)
- Start refused: «Impossibile avviare la registrazione: il microfono è occupato o non disponibile. Chiudi le app che lo usano… e riprova.» (before, the mic button just did nothing).
- Pause or resume refused: says the recorder refused, probable cause another app holding the microphone, and the action (send what you have, or discard and record again). The state toggles only when the recorder accepted the call.
- All text is in `values/` and `values-it/` strings.

### 430.4 Tests and what is verified
`VoiceRecordingModelTest`: the 2 s confirmation threshold, level history (order, padding, cap, clear), active-time pause/resume and reset, discard of a staged note (file deleted, state cleared), send (uploaded, file deleted). The existing `VoiceNoteStagingTest`, `VoiceRecorderTest`, `ConversationScreenTest` pass. Not verified: running on a device, the real `MediaRecorder` pause/resume/cancel (cannot be unit-tested here), the look of the panel.
