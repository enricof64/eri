## 161. Real-time voice: early transcript at the pause, end-of-utterance hint, first piece to the voice at once, barge-in after `done` (2026-11-05, branch `feat/voice-realtime`)

**Why.** A spoken question took 2.0–3.4 s from the end of speech to the first byte of ERI's voice (median 2.5 s). Measured on this host with the real components (whisper-gpu, `eri-nothink` = qwen38-27b on llama-swap, xtts through pocket-tts-proxy), test audio synthesized by the TTS (never the owner's conversations), sent like the phone does (32 ms frames in real time, `scripts/ws_client.py --phone`), 6 phrases × 2–3 rounds:

| step (warm) | before | after |
|---|---|---|
| VAD endpoint (silence that closes the turn) | 640 ms fixed | 416 ms when the sentence reads finished (hint at 384–480 ms), 960 ms when clearly not |
| STT after `audio_end` | 210–270 ms | 0 (done during the pause, 210–230 ms) |
| LLM first token (from the call) | 460–880 ms | same (not touched: ~360 ms of it is the engine restoring its prompt checkpoint, `cache_source: checkpoint`) |
| first text → first piece sent to the voice | up to the end of the first sentence (≈110 chars) | ≤ 44 chars: first comma, or before a conjunction, or between two words |
| voice of the first piece | 160 ms + ~8 ms/char idle, ×1.5–2 while the LLM generates (both on the GPUs): 230–1500 ms | 120–600 ms |
| **end of speech → first voice byte** | **1955–3385 ms, median 2542** | **1237–2043 ms, median 1846** |

A second paired run in the same hour: median 2622 → 1899 ms; with `hello.partials` (the pill) the same once the host is quiet (hints at 416 ms), 50–200 ms later when a partial is still in the STT at the pause. Short answers («Merci.») are at 1.2–1.4 s; an answer whose first clause is long at 1.7–2.0 s. The test copy of brain-assist had an empty `/data` (prompt 9k tokens instead of 12k): the server-side numbers before/after are comparable step by step, not the absolute prompt cost. The phone's own output latency (AudioTrack, Bluetooth) comes on top on both sides.

### 161.1 Early transcript at the pause (`audio_pause` / `audio_resume`, `endpoint`)

- `ready.features` lists the client messages a server understands beyond §1.3: `["audio_pause", "played"]`. A phone sends them only when listed (an older server would answer `ws.unknown_type`), and an older phone simply never sends them.
- Phone: when the silence after the voice reaches `VoiceConfig.pauseHintMs` (160 ms) and the turn already has enough real voice (`SpeechEvidence`), it sends `audio_pause {turn_id}`; voice again → `audio_resume {turn_id}` and the normal end silence again. Again a pause → a new `audio_pause`.
- Server (`ws.Conn.start_early`): transcribes the audio received so far with the same path as the final (`transcribe_speech`, speech evidence, cue echo removed). The live partials of §91 stop meanwhile (one transcription at a time on the STT) and restart on `audio_resume`; with `hello.partials` the early transcript is also sent as a tentative `transcript {final: false}`.
- It then answers `endpoint {turn_id, complete, stt_ms}` when `voice_rt.utterance_complete` can tell: `true` for a sentence ending with `?`/`!`/`.` of at least two words, `false` for one ending with `,` `;` `:` `…` or (Italian) on a word a sentence cannot end with («e», «di», «della», «perché», «però», fillers); nothing when it cannot tell («Ehm.», no punctuation). The phone closes the turn after `completeEndSilenceMs` (416 ms; at once if the silence is already that long) or waits `incompleteEndSilenceMs` (960 ms). A hint for an older pause (the user spoke since) is ignored.
- At `audio_end` the early transcript is the final one when it is for the same turn, no `audio_resume` came, and the audio after it is only silence (`voice_rt.quiet_after`: no 32 ms window above −42 dBFS — so a lost `audio_resume` cannot drop words). Otherwise it is cancelled and the audio transcribed as before. `timings.stt` is then the wait after `audio_end` (usually 0) and `timings.stt_early` how long before `audio_end` it was started.
- `VOICE_EARLY_STT=0` turns it off (no `endpoint` either; `ready.features` unchanged, the server just ignores the pauses).
- Not done: starting the LLM turn on the early transcript. With the hint the turn closes ~30 ms after the hint arrives, so a speculative turn would gain about that, against the risk of tools run for a sentence the user had not finished.

### 161.2 The first piece reaches the voice at once (`ws.Speaker`, `voice_rt.first_piece`)

The voice engine renders a piece whole before its first byte, so the length of the first piece is the wait for the first audio. Only for the **first** piece of an answer: cut at the first `,` `;` `:` followed by a space at ≥ 12 characters (not right after «e»/«di»…: «giorno e,» is no pause), else from 32 characters before a conjunction (perché, quindi, mentre, quando, ma, però, così, che, se, dove, oppure, invece…; not «e»/«o», which join list items), else past 44 characters between two words, never after an article or a preposition. A sentence that ends earlier goes as before. The rest of the answer is cut by sentence as before. `timings.tts_first_piece` = ms from the turn's start to the first piece sent to the TTS (with `tts_first_audio` it splits text wait from voice synthesis).

### 161.3 Barge-in after `done`; the interrupted answer in the history

- The voice is made faster than it plays (xtts ~6× real time), so the server usually sends `done` while the phone still plays the answer for seconds. Until now a barge-in in that window opened the new turn but **did not stop the voice** (`interruptCurrent` returned early for a finished turn). Now the voice stops at once, and the phone sends `played {turn_id, played_ms}` — how much of this answer's audio really played (`AudioPlayback.playedMs`, from the AudioTrack head since this answer's `audio_start`). The stop button does the same.
- Server (`ws._played`): from the pieces it spoke (text and audio ms each, `Speaker.pieces`) it computes what was heard (`voice_rt.heard_until`, 250 ms of slack for the device's latency; a piece cut halfway counts its share of words). If something was not heard: the stored assistant message gets `meta.interrupted {heard, not_heard, played_ms}` (`HistoryStore.update_message_meta`; the text stays whole, the app shows it), and the session's copy of the answer — and any later reload of the conversation (`context_messages`) — reads «<heard> [Spoken aloud and interrupted by the user here: the rest of this answer was NOT heard: «…»]». The next turn does not assume the user knows the rest. Nothing is sent back; an unknown turn or a full playback changes nothing.
- A barge-in before `done` is unchanged: `cancel`, and §16.8.2's note of the interrupted turn.
- Echo: unchanged — microphone `VOICE_COMMUNICATION` with the platform `AcousticEchoCanceler` and `NoiseSuppressor`, voice on `USAGE_VOICE_COMMUNICATION` in communication mode (`CommunicationRoute`), `BargeInGate` as second defence; Android Auto keeps its own source and usage (§6).

### 161.4 The «one moment» cue only when the answer takes long (`EarconPolicy`)

The ACK cue of §41 played at every turn, landing on ERI's first words when the answer was quick. Now it plays when the server reports work in progress (a `status`: a tool is running, the model is queued) or after `ackAfterMs` (1.5 s) of thinking with nothing arrived. Never fake words: the cue is the person's own pack.

### 161.5 Apps

All voice paths share `AssistVoiceSession` + `TrackPlayback`: the side-key Assist (pill), Android Auto (`CarVoiceController`) and ERI Chat's voice mode get 161.1–161.4 with the new APKs; ERI Note's dictation does not use `audio_pause`. New messages in `core:model` (`ClientMessage.AudioPause`, `AudioResume`, `Played`; `ServerMessage.Endpoint`; `Ready.features`).

### 161.6 Measured but not changed (server settings, see the PR's «How to deploy»)

- **xtts streaming.** On a test copy of `eri-xtts` (same image and model, GPU1, 1.0 GB): `inference_stream(stream_chunk_size=20)` gives the first audio in 123–128 ms idle and 214–230 ms while the LLM generates, whatever the piece's length, against 262–546 / 557–943 ms for the whole piece. Streaming the first piece would take another ~150–400 ms off (projected median ≈ 1.5 s). It needs the anti-babbling cap of `_synth` (regenerate when the token cap is hit) rethought for a stream.
- **LLM first token.** 14–45 new tokens on a cached 9k prefix cost 354–378 ms of prompt time on qwen38-27b (`cache_source: checkpoint`, ~25 ms/token: the hybrid model restores a state checkpoint), plus ~14–20 ms per generated token. An engine setting, out of this change.
- STT: whisper-gpu answers in 210–230 ms for a 2–3 s question; no setting to change.

**Tests.** `brain-assist/tests/test_voice_realtime.py` (first piece cuts, end-of-utterance reading, quiet tail, heard split, the first piece alone to the TTS, `ready.features`, early transcript reused with one STT call and `stt_early`, unfinished hint, resume and loud tail transcribe again, `VOICE_EARLY_STT=0`, partials, `played` marking the message, the session and a reload, full playback and unknown turns ignored). Android: `VoiceSessionTest` (pause hint and early close, unfinished waits longer, resume and a late hint ignored, no hint for an older server, barge-in after `done` stops the voice and sends `played`), `EarconPolicyTest` (ACK only on status or after 1.5 s), `WsMessagesTest` (the new messages). `scripts/ws_client.py --phone legacy|early [--partials] [--timings]` reproduces the measurement.

