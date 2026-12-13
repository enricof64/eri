## 897. Pill: one voice volume («assistant» or «call») and a log of TTS gaps (2026-12-12, branch `pill-voice-volume`)

Two things reported after using the pill: the opening cue («buongiorno») answered to the *digital assistant* volume while the spoken answer answered to the *call* volume; and the voice froze for about 20 s in the middle of an answer.

### 897.1 Why there were two volumes

- The earcon player (§41) used `USAGE_ASSISTANT` unless the phone was already in communication mode. The cue plays when the pill opens, BEFORE the microphone opens, so: assistant stream.
- The microphone opening puts the phone in `MODE_IN_COMMUNICATION` (`CommunicationRoute`) and the spoken answer then plays as `USAGE_VOICE_COMMUNICATION` (`TrackPlayback`), because the hardware echo canceller of the phone only removes ERI's own voice from the microphone when the microphone (`VOICE_COMMUNICATION` source) and the output are in that pair. In communication mode the volume keys move the *call* slider.

### 897.2 The setting: Profili → «Volume della voce»

A choice of this phone (`VoiceVolumeStore`, default **Assistant**), read when a pill session opens and by every cue:

| Setting | Cues and answers play as | Communication mode while the microphone is open | Volume keys |
|---|---|---|---|
| **Assistant** (default) | `USAGE_ASSISTANT` | no | the «digital assistant» slider, always |
| **Call** | `USAGE_VOICE_COMMUNICATION` (cue too) | yes (as before) | the call slider, always, cue included |

The rule lives in `VoiceVolumePolicy` (shared code, unit tests in `VoiceVolumeTest`); `VoiceStream.toUsage()` is the Android mapping. Only the pill uses it: the in-app voice chat (ERI Chat, §513) and car mode are unchanged.

### 897.3 The risk of «Assistant», and how to go back

Without communication mode the phone's echo canceller may have no playback reference. The microphone is still opened with the `VOICE_COMMUNICATION` source and the `AcousticEchoCanceler` / `NoiseSuppressor` effects are still attached where the device offers them, and the software `BargeInGate` (§82) stays as the second defence, but **on the loudspeaker ERI can hear itself and interrupt its own answer**. Headset or earpiece are not affected.

Test procedure (on the phone, with the loudspeaker): open the pill, ask for a long answer (for example «raccontami una storia di un minuto»), do not speak, and check that the answer is not cut. Repeat with the TV or music at a normal level. If it is cut, or the first words after the answer are eaten: Profili → «Volume della voce» → **Volume della chiamata**; it takes effect at the next opening. The log line `microfono aperto: sorgente=… AEC=…` (tag `BrainVoice`) says whether the canceller attached.

### 897.4 TTS gaps

A frozen voice is a gap between two pieces of audio. Two numbers-only diagnostics (no spoken text is ever logged):

- **Server** (`assist.tts` logger, `speech_stream` in `assist/llm.py`): when the wait for the first audio of a piece, or any pause between two chunks, exceeds `TTS_GAP_LOG_S` (default 2 s; `0` turns it off), one warning with the length of the gap and the number of characters of the piece.
- **Phone** (`TrackPlayback`, tag `BrainVoice`): a pause longer than 2 s between two audio blocks of the same answer, and the duration of every re-buffering (the player pauses when its reserve runs out and resumes at 300 ms: `voce: riserva esaurita…`, `voce: ripresa dopo … ms`).

What the code can and cannot say: the client player does not stall by itself (it waits for 300 ms of reserve and plays as soon as it has it, §6 «riserva anti-scatti»); a 20 s hole therefore means the audio did not arrive for 20 s. **Cause of the 2026-12-12 freeze (found on the server side):** the voice proxy waited for the first audio of Chatterbox only up to 5 s; past that it fell back to pocket-tts, which, cold, needed about 19 s for its first audio. The proxy's limit was raised to 15 s. It was NOT a CPU shortage of the machine. The gap logs on both sides stay, so the next freeze can be told apart in seconds: a long «wait for the first audio» on the server is a slow synthesiser or a fallback; a long pause «mid-stream» is a stall inside one piece.
