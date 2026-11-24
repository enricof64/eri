## 441. ERI Task's orb dictates with ERI's own STT, never Google's recogniser (2026-11-23, branch `fix/note-orb-stt`)

Tapping the orb of the quick-add bar in ERI Task launched `RecognizerIntent.ACTION_RECOGNIZE_SPEECH`: the system's
Google dialog («Google speech services convert audio to text, shared with the app») took the microphone and the audio went
to a third party. ERI has its own speech-to-text (whisper on the server, sherpa-onnx on the phone); no app of the family may
hand audio to a recogniser it does not own.

### 441.1 Behaviour

- The orb records on the phone (`MicCapture` + Silero VAD, microphone permission asked on the first tap, `RECORD_AUDIO` in the
  manifest) and transcribes with the server: live socket `/v1/app/transcribe/ws` (partials), `POST /v1/app/transcribe` as the
  fallback. The text goes into the quick-add line, so the parse chips show what was heard (as before). Orb: listening while
  recording, thinking while transcribing, error on failure. A second tap stops.
- Offline (no server): the tap opens ERI Brain's pill (`Voice.pillIntent`), which has the on-device STT; without ERI Brain a
  message says that voice input needs the server (VPN or network). No text ever goes to a system recogniser.
- Errors (en/it): no speech, microphone unavailable, failed, permission denied, offline.

### 441.2 Code

- `ServerDictation` (`core:assist`, androidMain) is the one Android dictation session on top of `DictationSession`; ERI Note's
  `NoteDictation` was this code and is now a thin factory over it. `rememberWithMic` moved to `core:designsystem`
  (ERI Note and ERI Task share it). ERI Chat keeps its own composer dictation (it also has the on-device fallback).
- `Voice.route(recording, online, pillAvailable)` decides toggle / pill / unavailable (JVM test `TaskVoiceRouteTest`).
- Audit: no other app of the family starts `RecognizerIntent`. `CarVoiceConfirmer` (Android Auto yes/no confirmation) still uses
  `SpeechRecognizer`, preferring on-device, otherwise any installed service that is not ours (can be Google's): left as is,
  to be moved to the car's own STT.
