## 91. Live dictation: tentative text while speaking, the server's final replaces it (2026-10-20, branch `feat/dettatura-live`)

Until now a dictation (ERI Chat and ERI Code composers) and a spoken turn of the Assist pill showed the text only
after the person stopped: the audio was recorded, then transcribed in one go. Now the words appear **while the
person speaks**, drawn as tentative (muted, italic), and the whole-utterance transcription replaces them at the end.

### 91.1 Why the server, not the phone

The partials come from the same Whisper that makes the final (speaches on the GPU, `STT_BASE`, else LiteLLM),
re-transcribing the audio received so far about once a second:

- **Italian first.** The only streaming (OnlineStream) model the apps ship is the wake-word KWS (3.3 M, English
  keywords, not an ASR). sherpa-onnx publishes streaming zipformers for en/fr/de/es/zh but **none for Italian**;
  the Kroko community models (CC-BY-SA) include an Italian one, only unofficially repackaged for sherpa-onnx,
  ~155 MB, of unmeasured quality. Parakeet v3 (the offline pack) is multilingual but not streaming, ~640 MB, and
  lives only in ERI Brain (ERI Chat reaches it over IPC).
- **No jump at the end.** Partials from the same model with the same Italian context sentence are the final
  almost word for word: the field does not rewrite itself when the final lands. A weaker on-device model would.
- **Battery and size.** No model runs on the phone and the APK does not grow; the phone only streams the PCM it
  was already recording (32 KB/s). The dictation's audio is uploaded **once**, while speaking, so the final also
  arrives sooner than with an upload at the end.
- **Android `SpeechRecognizer`** was rejected: it opens its own microphone (no shared mic with our recording on
  most devices) and, with Google's recogniser, the audio leaves for a third party; the apps never use it.

Offline, in private mode, or with a server that does not have the socket yet, there are no partials and
everything works as before (the final text from the server POST, or from the phone's on-device STT).

### 91.2 `WS /v1/app/transcribe/ws` (dictation)

The streaming twin of `POST /v1/app/transcribe`. Bearer at the handshake (or `hello.token`), like `/v1/assist/ws`.

| Direction | Message |
|---|---|
| client → | `{"type":"hello","lang"?}` (absent = Italian, `auto` = detect) |
| ← server | `{"type":"ready","partials":bool}` (`false` = `STT_PARTIALS_MS=0`) |
| client → | binary frames, PCM16 mono 16 kHz, from the pre-roll of the first speech |
| ← server | `{"type":"partial","text"}`: tentative, the whole text so far, at most one per `STT_PARTIALS_MS` |
| client → | `{"type":"end"}` |
| ← server | `{"type":"final","text"}` (what the POST would return: `transcribe_speech`, filters included), then close |
| client → | `{"type":"cancel"}`: drop everything, close |
| ← server | `{"type":"error","code","message"}`, then close: `auth.*`, `audio.empty`, `audio.too_large` (10 MB, as the POST), `stt.*` |

No partial is ever sent after `final`. One connection = one dictation; the audio lives in that connection's
memory only (nothing stored; the logs carry sizes only).

### 91.3 `/v1/assist/ws`: `hello.partials`

A client that sends `hello.partials: true` gets, during a voice turn (between `audio_start` and `audio_end`),
`{"type":"transcript","turn_id","text","final":false}`, then the usual `final:true`. Clients that do not ask
(car mode, older apps, the web chat) get only the final, as before. The partials stop before the final STT
starts, so a `final:false` never follows the `final:true` of the same turn.

### 91.4 How partials are made (`assist/live_stt.py`)

- Every `STT_PARTIALS_MS` (default 1000; `0` = off), if at least 0.5 s of new audio arrived (the first after
  0.8 s), the audio not yet committed goes to `llm.transcribe_partial`: one request, `response_format=json`, the
  same model, language and Italian context sentence as the final, the text filter (`stt_filter.clean_text`), no
  speech-evidence call.
- Windows: once the open window passes 20 s its last text is committed and later partials transcribe only the
  audio after it, so a long dictation costs the same per partial.
- One transcription at a time per stream; when the GPU is slower than the interval, partials are skipped, never
  queued. A failed partial ends the partials of that utterance (the final is unaffected).

### 91.5 Clients

- **Shared logic** (`core:assist`, `DictationSession`): one `AudioCapture`, two consumers. The frames the session
  keeps for the fallback are also queued to a `LiveDictation` (`ServerLiveDictation` over
  `TranscribeApi.openLive`, connect timeout 4 s). `DictationState.partial` is throttled (at most one change per
  400 ms, leading and trailing). At the end `DictationMerge.final` picks the live final, else the fallback (server
  POST, or the phone offline: `ChatTranscriber`), else the last partial, so what was on screen is never lost. An
  empty final means «no speech», not the partial. The live final waits at most 10 s, then the fallback runs.
- **ERI Chat and ERI Code composers** (`app-chat`): the partial is a `VisualTransformation` suffix of the field
  (muted, italic). The field's value, cursor and selection are never touched, and the final is inserted
  (`DictationSession.insert`) exactly where the partial was drawn. The placeholder hides under a partial. The
  final and the partial's removal happen in the same main-thread step.
- **Assist pill** (`androidApp`; `VoiceController` sends `hello.partials: true`): `VoiceState.partialTranscript`
  in the bar while listening and thinking (quoted, italic, the newest words when long; partials replace each
  other in place, without the bar's fade), in the expanded view and in the pill's chat. Car mode does not ask.
- Not changed: ERI Chat's hands-free voice chat, ERI Note's and ERI Task's dictation.

### 91.6 Configuration and tests

`STT_PARTIALS_MS` (brain-assist env, default 1000, `0` = off). Tests: `brain-assist/tests/test_live_stt.py`
(windows, throttling, the socket, `hello.partials` on and off); `core:assist` `DictationTest`
(`LiveDictationTest`, `ServerLiveDictationTest`) and `VoiceSessionTest`; `core:network` `TranscribeApiTest`.

