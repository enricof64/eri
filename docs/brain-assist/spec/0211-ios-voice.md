## 211. iOS: voice (2026-11-15, branch `feat/ios-voice`)

No brain-assist change: the WebSocket contract of §1.3 is unchanged and the iOS client speaks it as Android does.

- **Verified protocol facts** (read from `AndroidAudio.kt`, `VoicePorts.kt` and §1.3, not assumed): the phone sends PCM16 little-endian, mono, **16 kHz**, as binary
  frames of **512 samples (32 ms)** after `audio_start`; `hello.audio_format` is `pcm16_16k`. The server answers `audio_start {turn_id, sample_rate}` (24 kHz today),
  binary PCM16 mono frames, `audio_end`. Barge-in lives in the common `AssistVoiceSession` (`BargeInGate`, `cancel`, `playback.stop()`); the microphone stays open
  while ERI speaks, so iOS needs no barge-in code of its own, only an echo canceller.
- **Common** (`core/assist/commonMain`, `assist/voice/`): the existing ports (`AudioCapture`, `AudioPlayback`, `VoiceActivityDetector`) were already platform-free and are unchanged;
  Android is untouched. New: `VoiceAudioMath.kt` (pure: `FrameChunker` turns tap blocks of any size into exact frames, `pcm16ToFloat`, `OutputLevelTimeline` = 40 ms levels tied to frames
  played, `PlaybackReserve` = the 450 ms / 300 ms anti-stutter reserve of `TrackPlayback`); `VoiceSystem.kt` (`AudioSystemEvent` Interrupted/Resumed/RouteLost, `MicPermission`,
  `VoiceAudioKit` = capture + VAD + playback + system events, `VoiceOrbMode` with the five names of `OrbMode` and `VoicePhase.orb()`, the same mapping as the Android pill,
  `AppleAudioNotifications` raw-value mapping); `VoiceChatSession.kt` (the platform-free half of `ChatVoiceChat`: start, tapMic, toggleMute, stopAnswer, end, `state` with
  `orb` and `inputLevel`, `outputLevel()`; an interruption stops ERI and closes the microphone, the end of it leaves the microphone to the person's tap, a lost route stops the voice).
  The screen binds `rememberVoiceVisuals(state.orb mapped by name, { state.inputLevel }, session::outputLevel)`.
- **iOS** (`iosMain`, `assist/voice/IosAudioSession.kt`, `IosAudio.kt`): `IosVoiceAudio().kit()` (a fresh set of ports per conversation: a released playback is dead). **One shared `AVAudioEngine`** for microphone and speaker with voice processing enabled on
  the input node before start (that is the echo canceller: `.voiceChat` alone does not cancel the echo of an engine, and there is no Silero on iOS, only `EnergyVad`, so without it
  ERI's own voice would trigger barge-in). Session `.playAndRecord` + `.voiceChat`, options default-to-speaker and allow-Bluetooth; activated by the first user of the engine, deactivated
  (`notifyOthersOnDeactivation`) after the last stops it. Microphone: input tap → `AVAudioConverter` (input-block API, rebuilt when the input format changes) → PCM16 16 kHz mono → `FrameChunker`.
  Speaker: `AVAudioPlayerNode`, Float32 mono at the announced rate, buffers scheduled with the `dataPlayedBack` callback (so `drain()` waits for what has really left, like Android's `awaitPresented`),
  generation counter against callbacks fired by `stop()`. Observers: session interruption, route change, `AVAudioEngineConfigurationChange` (the engine stops by itself: tap and player are rebuilt and it restarts).
  Permission: `IosMicPermission` (`AVAudioApplication` on iOS 17+, `AVAudioSession` before). Guards against the Objective-C exceptions Kotlin cannot catch: tap format checked (rate and channels > 0), `removeTap` before `installTap`.
- **App needs**: only `NSMicrophoneUsageDescription` (already there). No background audio mode (out of scope).
- **Not done / not verified**: no real conversation was run on a device; Silero VAD (energy VAD instead), wake word, offline STT, on-device Gemma and CarPlay are out of scope; the speaker's volume under voice
  processing and the barge-in quality on the speaker are to be tried by ear; `playedMs`/level use the player's clock bounded by the completed chunks (unverified through an underrun).
- Tests: `VoiceAudioMathTest` and `VoiceChatSessionTest` (common: chunking, levels, reserve, mappings, interruption/mute/permission/end with a fake kit); on the iOS simulator `IosPlaybackTest` plays a tone through the real engine and checks `drain()` returns and `stop()` from another thread does not hang (locks are never held while a node is stopped or detached: its completion handlers take them), and `IosVoiceSmokeTest` opens the microphone only if the permission is granted, otherwise skips (the simulator suite does not get the permission, so that path ran skipped).


