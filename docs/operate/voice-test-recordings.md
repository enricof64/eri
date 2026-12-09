# Test recordings: ERI's voice in noise

Goal: measure how often ERI fails in a noisy place with speaker verification **off** and **on**, using the same questions, and get numbers.
Design and rationale: `docs/design/2026-12-08-voice-in-noise.md`, SPEC §850.
This is about recognising **your** voice when you speak. ERI's own speaking voice and its voice cues are a different thing: see [voices.md](voices.md).

## 1. Install the test app

1. Obtainium → ERI Brain → update to the test build (the `v1.0.N` release you were pointed to).
2. Open ERI Brain, tap the profile icon and scroll to **"My voice recognition"**. It is off.

## 2. Enroll your voice (once, ~3 minutes)

1. **Download the model** (28 MB, once, preferably on Wi-Fi).
2. **Record my voice** → read and tap *I consent* (the voiceprint is stored encrypted on your ERI server and shared with your devices; audio is not stored).
3. Five steps of ~12 seconds each: normal, quiet, loud, far (phone on the table), with TV/radio playing low. The text to read is on
   screen; if a step is rejected (too short, too noisy) the app says why: repeat it.
4. You can add more languages later ("Add a language…"). For languages without a script, speak freely for ~20 s.
5. **Do not turn on** "Use voice recognition" yet.

## 3. The recordings (in the noisy place)

Turn on **"Record test session"** (bottom of the card). From now on every conversation with ERI is saved on the phone.

**Round A: recognition off** ("Use voice recognition" off)
- Open the pill (side button) and ask **10 real, short questions**, one at a time, pausing a few seconds between them (weather, a
  reminder, "what time is it in Tokyo", etc.). Let the people around keep talking.
- Once, ask for something long ("tell me a one-minute story") and **stay silent**: note whether ERI interrupts itself.
- If the conversation gets stuck listening without answering, wait 20 seconds and note the time.

**Round B: recognition on** (turn on "Use voice recognition")
- Repeat **the same 10 questions**, in the same place with the same noise, plus the long story.

**Round C (control, quiet room)**: 5 questions with recognition on (it must not get worse than before).

**Noise only**: 5 minutes with the pill open and listening, **without speaking** (ERI must not open empty turns).

For each round write down: how many questions you asked (needed for `--expect`), how many answers arrived, how many times ERI interrupted
itself, how many times it stayed listening without answering.

When done, **turn off "Record test session"**.

## 4. Where the files go

`Download/ERI-voce-test/` (Files app → Download): for each session a `voce-YYYYMMDD-HHMMSS.wav` (microphone audio, 16 kHz mono) and a
`voce-YYYYMMDD-HHMMSS.log.txt` (timings, turns, scores, verifier cost). The WAV contains your voice and
the voices around you: do not put it in a repo or a chat; delete it when the test is over.

**They also go to the server.** While «Record a test session» is on, each session is sent to your ERI server when you stop (if the upload fails, e.g. no
network, it is retried later; nothing is sent while the switch is off). On the server the files are only yours, never enter your memory or search, and are deleted after
30 days. In the same card the last sessions are listed with **Delete from the server** and **Delete from the phone**. They land in
`<DATA_DIR>/voice-test/<your user id>/` inside the brain-assist container (`VOICE_TEST_DIR`, `VOICE_TEST_MAX_MB`, `VOICE_TEST_RETENTION_DAYS` change the folder, the size cap and the retention).
Remember the audio holds the voices of the people around you.

## 5. The numbers

On the PC (Python required):

```bash
uv venv ev && uv pip install --python ev/bin/python sherpa-onnx numpy
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx
ev/bin/python scripts/voice-eval/replay.py round-A.wav --silero silero_vad.onnx --expect 10 \
    --speaker-model wespeaker_en_voxceleb_CAM++.onnx --enroll your-voice-1.wav your-voice-2.wav --log round-A.log.txt
```

`your-voice-N.wav`: 10-30 seconds of only your voice in a quiet room (the session recording itself works if only you speak).
The script prints, **without** and **with** recognition: turns opened, answers, rejected as "not you", **stuck at 20 s**, lost questions and
empty turns (estimates from `--expect`) and the verifier's ms on this PC. From the phone log: barge-ins, rejected turns and **ms (wall and CPU)
per window on your phone**. There is no WER: that needs Whisper on the same recordings.

Send the script's numbers and your notes from section 3: they decide the thresholds (`acceptAt`/`rejectAt`) and whether the "Strict"
sensitivity is needed.
