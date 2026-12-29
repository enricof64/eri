## 1012. Wake word battery: speech gate on by default, tuned by an A/B on the real model (2026-12-29, branch `wake-battery-drain`)

**Problem.** An owner measurement (Android batterystats estimates) put the whole app at about 49 mAh/h while the wake word was listening (the figure also includes other foreground services of the app: a places fix service and the voice-interaction service, so the wake-word share is not isolated). The microphone is open all day and the keyword model (sherpa-onnx zipformer, 1 thread) runs on every 32 ms frame. The measurement was taken **without** the existing «Battery saver listening» mode (commit `ed1258254`: `GatedWakeWord` + background thread priority), which was off by default and easy to miss.

**What the existing mode does.** `GatedWakeWord` runs an energy VAD (`EnergyVad`) in front of the model: frames below the speech threshold are only kept in a pre-roll ring; when speech starts the model stream is reset and the pre-roll is replayed, and a hangover keeps feeding after speech ends. Pause rules (calls, another app recording) apply in both modes. It does NOT close the microphone, so the audio-path cost and the AudioIn wake lock remain.

**Changes.**
- The mode is now **on by default** (an explicit stored choice wins; a phone that never touched the switch gets the gate after the update: one switch to turn it off). This is a judgement call, one constant (`OfflineVoiceSettings.batterySaver`, `wake_battery_saver`) to flip back. The setting text says it is recommended and that always-on listening can cost a noticeable share of the battery (an estimate).
- Gate values retuned after the A/B below: `minRms` 60 to 25, `ratio` 2.5 to 1.5, pre-roll 400 to 800 ms, hangover 800 to 1200 ms. More permissive: it lets more frames through, never fewer.
- `WakeWordService` reads 4 frames (128 ms) per blocking `AudioRecord.read` and still hands the model 32 ms frames one by one: the listener thread wakes 8 times per second instead of 31; detection is unchanged.

**A/B (`scripts/voice-eval/kws_gate_ab.py`, real model with the phone's config, invented synthetic speech).** Keyword «Hey Eri» (18 positive clips) and neutral sentences (18 negatives) read by 6 synthetic voices, scaled to a chosen speech RMS (PCM16 scale), mixed with white room noise at RMS 25, 3 repetitions; the model stream is reset with `reset_stream`, as on the phone. Hits out of 54, paired = clips the ungated run caught and the gated run missed (lost) or the reverse (won):

| speech RMS | ungated | gated (25/1.5/800/1200) | paired lost / won |
|---|---|---|---|
| 1500 | 22 | 31 | 2 / 11 |
| 600 | 20 | 24 | 5 / 9 |
| 300 | 17 | 18 | 6 / 7 |
| 150 | 7 | 10 | 1 / 4 |
| 80 | 7 | 6 | 2 / 1 |

False accepts on the negatives: 0 in every cell, both modes. Ten minutes of room noise alone: 0% of frames reach the model with the gate (100% without). The previous values (60/2.5/400/800) lost quiet speech clearly (RMS 300: 11/54 against 18/54 ungated), which is why they were loosened; the sweep of intermediate values is in the PR. Reading: no aggregate loss, but individual clips flip both ways (the model's decision depends on the stream state when a window opens), so a few clips are caught only by the ungated run. With only 6 synthetic voices and a stochastic model this is parity within noise, not proof of zero loss. Absolute recall is low because synthetic foreign voices are a pessimistic stand-in (see §178).

**Not measured.** A real microphone, real rooms and real speakers; the battery itself; onnxruntime CPU per frame on the phone. Expected effect (estimate): the model part of the cost falls roughly in proportion to the quiet share of the day (in the harness 100% to 0% in a quiet room, about 65% of frames in speech-dominated scenes); the microphone, audio path and the AudioIn wake lock are unchanged, so the saving is only the CPU part. The remaining lever is to stop listening while the screen is off or the phone is not charging, which loses hands-free use and is left to a later decision.

**Tests.** `GatedWakeWordTest` (core/assist): pre-roll recovers a soft onset (onset amplitude 20, below the threshold), the no-pre-roll control still loses it, repeated detection, hangover, fed-frame benchmark on synthetic scenes, VAD floor tracking, pause policy.
