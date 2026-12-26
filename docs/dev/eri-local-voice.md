# A local voice that matches the server's personalised voice (design only)

Status: **design, nothing built, no training run.** Generic and public-safe: no sample
audio, no real names. Companion of `lock-screen-assist.md` (the lock-screen panel now
speaks with the app's on-device voice; this note is about making that voice sound like
the personalised voice the server uses).

## 1. Where we are

| Piece | Today |
|---|---|
| Server voice | A personalised voice made by a zero-shot cloning TTS (Chatterbox, MIT code and weights) behind the OpenAI-style `/v1/audio/speech` endpoint, from a reference clip the operator supplies. Runs on a GPU, first audio about 1.4 s. |
| On-device voice | sherpa-onnx 1.13.8 (`androidApp/build.gradle.kts`, verified AAR in `third_party/`) running **VITS/Piper** voices: `VoicePacks.TTS_IT/FR/EN` (one speaker, "medium", about 67 MB archive, 83 MB installed, 22.05 kHz). Italian is a stock female voice. Fallback: the Android system voice. |
| Delivery | `VoicePacks` entries: a URL, a SHA-256, a licence string; downloaded by the app into private storage (`voice-models`), never inside the APK. |
| Chain | `OfflineVoice.ttsChain` = downloaded voice, then system voice (`LocalSpeaker` uses the same chain on the lock screen). |

The two voices differ in timbre (and possibly in gender) because the phone only has a
generic stock voice. The goal is "same character", not a perfect clone.

## 2. Options

| # | Option | Consistency | Work | Risks |
|---|---|---|---|---|
| A | Keep a stock Italian female voice (today), maybe swap for a nicer stock one | gender only | none to small | not the same voice |
| B | **Distil the server voice into a small VITS/Piper model** and deliver it as a per-profile voice pack | high (same timbre, simpler prosody) | medium: corpus, fine-tune, export, pack, delivery | quality, licences, GPU window |
| C | Voice conversion on the phone (a converter that turns the stock voice into the target) | high timbre, slower | high | a second model on the phone, latency, battery, moving target |
| D | Stream the server voice when online, stock voice offline | exact online, switches offline | small (reuse the voice session's hybrid connect) | audible switch, needs auth and a network on the lock screen, first audio 1.4 s |
| E | Run the cloning model itself on the phone | exact | not feasible (GPU model, hundreds of MB, seconds per sentence) | no |

## 3. Recommendation

B as the destination, D as the cheap stepping stone, A as the permanent fallback.
B keeps everything on the existing rails (sherpa-onnx VITS, `VoicePack`, the chain, the
fallback) so the app code change is small; the work is data and training, and it is
reproducible whenever the server voice changes.

## 4. How B works

1. **Corpus (server, private).** Take a few thousand Italian sentences from public-domain
   or CC0 text plus typical assistant replies written for the purpose (invented). Run the
   server's own text normaliser (numbers, dates, units) first, then synthesise each with
   the personalised voice. Target 2 to 4 hours of audio (30 to 60 minutes already adapts a
   medium checkpoint; more reduces artefacts). The cloning model sometimes repeats or
   drops words: **round-trip every clip through the server STT and keep only clips whose
   transcript matches** (the production WER for this setting is about 0.09, so expect to
   discard roughly one clip in ten). Clips are normalised to 22.05 kHz mono, trimmed.
2. **Fine-tune.** Start from a stock Italian Piper medium checkpoint (data CC0) and
   fine-tune on the corpus; single speaker, a few hours on one 16 GB card. Check by
   listening and by STT round trip on held-out sentences (invented text).
3. **Export** to ONNX, then to the sherpa-onnx VITS layout the app already loads
   (`model.onnx`, `tokens.txt`, `espeak-ng-data`, same sample rate).
4. **Pack** as `.tar.bz2` with a SHA-256 and a manifest; **never in the APK and never in a
   public release.**
5. **Deliver per profile.** A new endpoint (for example `GET /v1/app/voice-pack/local-tts`,
   authenticated, owner account only) returns `{url, sha256, bytes, lang}`; the app adds a
   dynamic `VoicePack` (same installer and `.ok` marker as today) and puts it **first** in
   `ttsChain` for that profile when installed. Remove from the account = remove the file.
6. **Text front end on the phone.** The server normalises numbers and dates before TTS;
   the phone must apply the same rules (or the pack mispronounces "14:05" and "26/12").
   Reuse the shared normaliser logic or port the rules to `core:assist`.

## 5. Sizes, latency, quality

- **Size**: same as the stock voice, about 65 to 85 MB download, about 85 MB installed.
  A "low" (smaller) VITS variant would be about 25 MB at lower quality.
- **Latency**: stock Piper medium through sherpa-onnx is expected to run well faster than
  real time on a mid-range phone with 2 to 4 threads; the app already logs a `MISURA` line
  per synthesis (`VoiceSelfTest`). **Not measured for this model**: measure on a reference
  phone before committing (first-audio and real-time factor).
- **Quality risks (Italian)**: a single-speaker VITS is flatter in prosody than the cloning
  model; espeak-ng stress errors on rarer words; artefacts inherited from the cloned
  corpus (hence the STT filter); a fine-tune on synthetic speech tends to sound "very
  clean, slightly robotic" next to the original. Expect "recognisably the same voice",
  not identical. Long answers are spoken sentence by sentence, as today.
- **Languages**: Italian first; French and English only if the owner wants them (the same
  recipe per language, three packs).

## 6. Licences and privacy

- Cloning model (Chatterbox): MIT code and weights, so synthetic audio made with it is
  clean to train on. **Do not use XTTS-class outputs** (CPML, non-commercial) as training
  data.
- Piper checkpoints: per-voice licence; start from a CC0-data checkpoint (the current
  Italian stock voice) and record the licence in the pack manifest.
- Piper tooling and the espeak-ng phonemiser data are GPL-3.0: training happens off-device,
  the pack is downloaded data, and the app (MPL-2.0) does not link or bundle them; keep
  `THIRD_PARTY_NOTICES.md` current.
- The reference clip and the synthetic corpus **stay on the server owner's machine**; the
  pack is a derived model, delivered only to that account's devices. If the reference
  voice belongs to another real person, their consent for this use is required.
- Nothing about the voice or the corpus goes in the public repo (only this design, the
  generic tooling, and invented test sentences).

## 7. Compute plan

Corpus synthesis and fine-tuning need the GPU. The production VRAM reserve (2048 MiB) is
never lowered, so **GPU work needs a window with production stopped**, agreed with the
owner in advance. Rough order of magnitude, to be confirmed on the first small run: corpus
generation a few hours (the server voice is near real time), fine-tune a few hours to a
day, export and checks under an hour. No GPU job is started by this note.

## 8. Phased plan

| Phase | What | Size |
|---|---|---|
| 0 | Done: lock screen uses the app's own voice chain (PR "lock-screen panel speaks with the app's own voice") | S |
| 1 | Measure the stock voice on a reference phone (first audio, real-time factor); optional hybrid D on the lock screen (online = server voice) | S |
| 2 | Corpus tool (repo, generic): sentence list, normaliser, synthesis client, STT filter, report. A 20-minute pilot corpus, listening test | M |
| 3 | Fine-tune and export in a GPU window; pack and checks | M |
| 4 | Delivery endpoint, dynamic `VoicePack`, chain order, settings switch "personal voice", tests | M |
| 5 | Normaliser parity on the phone; French and English if wanted | S to M |

## 9. Questions for the owner

1. Is "same character, slightly simpler" good enough, or is only the exact server voice acceptable (then D only)?
2. Does the personalised voice have the same gender as the female local voice you hear today? (Decides whether A already satisfies you.)
3. Whose voice is the reference clip, and does that person agree to a distilled copy on the phones? (Only your own recordings, or someone who consented.)
4. Italian only first, or also French and English?
5. Which phone is the reference device, and is about 85 MB of storage per language acceptable?
6. When can the GPU window happen (production stopped for the corpus and fine-tune), and for how long at most?
7. Should the lock screen prefer the streamed server voice when online (D), or always the local one for a constant voice?
8. May the pack be downloaded only by the account owner's devices (recommended), or also by family members?
