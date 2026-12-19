# Voices and voice cues

How ERI speaks, how to give it a voice of your own, and how to get the short pre-recorded phrases
(«cues»: *Good morning.*, *One moment.*, *All done.*) from your server onto the phones, in any language.

This is for the person running the server. Nothing here is needed for a first install: ERI works with the
phone's own offline voice and with any OpenAI-compatible speech service.

- [1. How ERI speaks](#1-how-eri-speaks)
- [2. Choosing or creating a voice](#2-choosing-or-creating-a-voice)
- [3. Voice cues: build a pack in any language](#3-voice-cues-build-a-pack-in-any-language)
- [4. Put the pack on the server and turn it on](#4-put-the-pack-on-the-server-and-turn-it-on)
- [5. What the phone does](#5-what-the-phone-does)
- [6. Limits today, and the smallest follow-ups](#6-limits-today-and-the-smallest-follow-ups)

## 1. How ERI speaks

There are three different things, and they do not depend on each other:

| What | Where it comes from | Whose voice |
|---|---|---|
| **ERI's spoken answers** | The server turns each sentence of an answer into audio with a speech service and streams it to the phone (`POST {TTS_BASE}/audio/speech`, OpenAI-compatible). | The voice named in **Settings → Instance → Voice and transcription → Voice** (`TTS_VOICE`), one per installation. |
| **Voice cues** (greeting, «one moment», «done», «error») | Short audio files in a **pack** on the server's disk (`EARCONS_DIR`), downloaded by the phone (SPEC §41). | Whatever you recorded or rendered into the pack. |
| **The phone's offline voice** | A voice pack downloaded from the app's settings (sherpa-onnx, Piper voices) and run on the phone, for when the server is unreachable. | A fixed voice per language; not your cloned voice. |

Your **voiceprint** (the profile that lets ERI recognise *you* when you speak, SPEC §850) is a fourth, unrelated
thing: see [voice-test-recordings.md](voice-test-recordings.md).

The speech service is **not bundled** in the repository (SPEC §819 explains why: licences). You point ERI at one:

| Variable | Meaning |
|---|---|
| `TTS_BASE` | Base URL of an OpenAI-compatible speech service, e.g. `http://tts:8000/v1`. Empty = go through the LiteLLM proxy. |
| `TTS_MODEL` | Model name sent with every request (default `tts-1`). |
| `TTS_VOICE` | Voice name sent with every request (default `alloy`). Also editable in **Settings → Instance → Voice and transcription**. |

Prefer a direct `TTS_BASE` to going through a proxy that buffers: audio then streams sentence by sentence, with the first
sound after a fraction of a second instead of after the whole sentence is rendered.

Test any service the way ERI calls it:

```sh
curl -s -X POST "$TTS_BASE/audio/speech" \
  -H 'Content-Type: application/json' \
  -d '{"model":"tts-1","voice":"alice","input":"Hello, this is a test.","response_format":"wav"}' \
  -o test.wav
```

If this returns a playable `test.wav`, ERI can use the service, and so can the cue builder below.

## 2. Choosing or creating a voice

**A named voice** is the easy case: services with ready-made voices (Kokoro, Piper, a cloud API) accept the voice name
as `TTS_VOICE`. Pick a voice that speaks your language natively; a voice for another language reading your text sounds
accented.

**A cloned voice** is made from a recording of the person. Two rules before anything technical:

- **Use only a voice you have the right to use**: your own, or someone who agreed to it. A character voice or a
  dubbing actor from a film or a game belongs to its owners; do not use it in anything you publish or share.
- **Never commit voice files or profiles to a repository.** A reference recording and the profile computed from it are
  personal data. Keep them on the server, outside the code tree.

### Reference audio

What makes a clone good is mostly the recording, not the settings:

- **One speaker, nothing else**: no music, no room noise, no reverb, no other voices.
- **24 kHz or more.** A 16 kHz or phone-call recording has no highs: the clone is dull however good the model is.
  Check with `ffprobe -hide_banner your.wav` (sample rate) and listen with headphones.
- **30 to 60 seconds** in total, normal pace and tone, in the language you will use. Several clean clips of 6 to 10 seconds
  from different sentences work better than one long clip, and better than a single short one: on our own tests, a profile
  built from twelve clean clips resembled the real speaker measurably more than the same engine's profile from one 7-second
  clip.
- **Mono WAV, 24 kHz or the original rate**, no heavy compression, no normalising tricks:
  `ffmpeg -i in.m4a -ac 1 -ar 24000 -c:a pcm_s16le ref.wav`.
- Drop clips that clip (peaks at the maximum), breathe heavily or start or end mid-word.

### Building the profile

How the reference becomes a voice depends on the engine. The speech services of the reference deployment are **host
software outside this repository**, so this is the generic procedure; check your engine's own documentation.

| Engine type | How the voice is made | Notes |
|---|---|---|
| **XTTS-v2 style** (GPU) | The reference clips are turned **once** into a «conditioning profile» (a speaker embedding plus a GPT conditioning latent) that the server loads at start-up. | Sampling settings change little: the profile is what matters. Its licence (Coqui CPML) is non-commercial: see SPEC §819. |
| **Kyutai pocket-tts style** (CPU) | The reference WAV is given **with each request**, as a file or a URL the TTS service can fetch; no build step. | Streams with the first audio in a fraction of a second on a CPU. A clean 10 to 30 s WAV is enough. |
| **Named voices** (Kokoro, Piper, a cloud API) | Nothing to build: choose a name. | No cloning. |

For an XTTS-v2 style server with the `coqui-tts` Python package, the profile is built like this (run it where the model
files are; it needs no GPU, a few minutes on a CPU):

```python
import torch
from TTS.tts.configs.xtts_config import XttsConfig
from TTS.tts.models.xtts import Xtts

cfg = XttsConfig(); cfg.load_json("model/config.json")
model = Xtts.init_from_config(cfg)
model.load_checkpoint(cfg, checkpoint_dir="model", use_deepspeed=False, eval=True)
clips = ["ref/clip1.wav", "ref/clip2.wav", "ref/clip3.wav"]        # 30 to 60 s in total
with torch.inference_mode():
    latent, embedding = model.get_conditioning_latents(
        audio_path=clips, gpt_cond_len=30, gpt_cond_chunk_len=6, max_ref_length=60)
torch.save({"gpt_cond_latent": latent, "speaker_embedding": embedding}, "model/voice_profile.pt")
```

Restart the speech service so it loads the new profile, then run the `curl` test above and listen. Keep the old profile
file next to it so you can go back.

Then set the voice the way your service names it (`TTS_VOICE`, or the service's own default voice) and hear a few
real answers before you build the cues.

## 3. Voice cues: build a pack in any language

A **cue pack** is a directory of short audio files plus a manifest, `earcons.json` (SPEC §41):

```json
{"name": "My cues",
 "events": {
   "greet": [{"file": "greet_good_morning.mp3", "text": "Good morning.", "when": ["morning"]},
             {"file": "greet_welcome_back.mp3", "text": "Welcome back."}],
   "ack":   [{"file": "ack_right_away.mp3", "text": "Right away."}],
   "done":  [{"file": "done_thats_done.mp3", "text": "That's done."}],
   "error": [{"file": "error_didnt_work.mp3", "text": "That didn't work."}]}}
```

| Event | The phone plays it when |
|---|---|
| `greet` | The assistant pill opens (dropped if you start talking first). |
| `ack` | A request is taking a while: once per turn, after the sentence ends and before the first words of the answer. |
| `done` | A device action succeeded, or an answer was complete without being spoken. |
| `error` | The turn ended with an error. |

`when` (optional) is the time of day on the phone's clock: `morning` 05:00 to 13:59, `afternoon` 14:00 to 17:59,
`evening` 18:00 to 22:59, `night` 23:00 to 04:59. A greeting tagged `morning` plays only then; a file without `when`
plays at any hour. If **no** greeting fits the hour, the pill opens in silence, so always keep one untagged greeting or
cover all four parts.

`text` is what the cue says. It never reaches the phone. The server uses it to strip a cue that leaks into the microphone
from a voice transcript (SPEC §41.5), and it only does so for cues of **8 letters or more**: write cues of two words or
more.

Limits the server enforces: at most 2 MB per file, 16 files per event, file names of letters, digits, `.`, `_`, `-`;
formats `.mp3 .ogg .opus .wav .m4a .aac`. A cue is a second or two.

### The builder

`scripts/voice/make_cue_pack.py` renders the phrases with **your** speech service, keeps the best take of each, cleans
the audio and writes the manifest. Standard library only; it uses `ffmpeg` if it is installed (trimming, loudness,
mp3 at about 10 to 25 KB per cue).

```sh
python3 scripts/voice/make_cue_pack.py \
  --base-url http://tts:8000/v1 --voice alice --lang en \
  --takes 4 --stt-url http://stt:8000/v1 \
  --out ./my-cues
```

| Option | What it does |
|---|---|
| `--base-url`, `--voice`, `--tts-model` | Your speech service, voice and model name (what you tested with `curl`). |
| `--api-key-file` | A file holding the bearer token, if the service wants one (`--api-key` also works, but shows in the process list). |
| `--lang` | Picks the shipped phrase set (`it`, `en`, `fr`, `de`, `es`) and tells the transcription service the language. |
| `--phrases FILE` | Your own phrases (below), for another language or other wording. |
| `--takes N` | Takes rendered per phrase (default 3). |
| `--stt-url`, `--stt-model` | An OpenAI-compatible transcription service (`POST /audio/transcriptions`, default model `whisper-1`). Each take is listened to and the one that says the phrase best is kept; a stray word or a long tail is the usual defect of a bad take. Without it the take of median length is kept. |
| `--out` | Where to write the pack. Use a scratch directory, **not** your live pack, until you have listened. |
| `--force` | Write into a directory that already has an `earcons.json` (the old manifest is kept as `earcons.json.bak-…`). |
| `--dry-run` | Print what would happen (cues, takes, requests) and call nothing. |

Run it with `--dry-run` first. The output is a directory such as `my-cues/` holding the audio files and `earcons.json`.
**Listen to every file**: a take can be well transcribed and still sound wrong.

### Another language, or your own wording

The shipped sets live in `scripts/voice/cue-phrases/` (`it.json`, `en.json`, `fr.json`, `de.json`, `es.json`).
For another language, copy one and translate the sentences, keeping the `id`s (they become file names):

```json
{"lang": "pt", "name": "ERI cues (Portuguese)",
 "events": {
   "greet": [{"id": "bom_dia", "text": "Bom dia.", "when": ["morning"]},
             {"id": "boa_tarde", "text": "Boa tarde.", "when": ["afternoon"]},
             {"id": "boa_noite", "text": "Boa noite.", "when": ["evening", "night"]},
             {"id": "estou_aqui", "text": "Estou aqui."}],
   "ack":   [{"id": "ja_vou", "text": "Já vou ver."}],
   "done":  [{"id": "tudo_feito", "text": "Está feito."}],
   "error": [{"id": "nao_deu", "text": "Isso não funcionou."}]}}
```

```sh
python3 scripts/voice/make_cue_pack.py --phrases my-phrases/pt.json --lang pt --voice alice ... --out ./cues-pt
```

The script warns about a day part with no greeting and about a cue shorter than 8 letters.
The voice has to be able to speak that language: a clone of an English speaker reads Portuguese with an English accent.

Cues you recorded yourself work as well: put the files in a directory named by prefix (`greet_*`, `ack_*`, `done_*`,
`error_*`) and run `python3 brain-assist/scripts/earcons_manifest.py DIR --texts sheet.tsv` to write the manifest.

## 4. Put the pack on the server and turn it on

There is no upload screen: the pack is files on the server's disk, put there by whoever runs the server.

1. **Make the pack visible to brain-assist.** The default compose file mounts only `brain-assist-data:/data`. Either:
   - **keep it in the data volume:** copy the directory in and point at it,

     ```sh
     docker compose cp ./my-cues/. brain-assist:/data/earcons
     ```

     and add `EARCONS_DIR=/data/earcons` to `brain-assist.env`; or
   - **bind-mount a host directory** with a compose override (`volumes: ["./earcons:/earcons:ro"]` on the
     `brain-assist` service) and `EARCONS_DIR=/earcons`.
2. **Recreate the service** once so the variable is read: `docker compose up -d brain-assist`. Later changes to the
   files need no restart: the server reads the manifest on every request and notices changed files.
3. **Say who may use it.** `EARCONS_USERS` is a comma-separated list of user ids; empty means the installation's owner
   only. Anyone else sees «no pack» and cannot download anything.
4. **Each person turns it on for themselves** in the Android app (Profiles → «Segnali vocali dell'assistente», shown only when the server offers a pack to that profile): the default is off, so a pack you add
   changes nothing until its owner opts in.

Check from a phone with the cues on, or with a token of that person:
`GET /v1/app/earcons` answers `{"available": true, "enabled": …, "pack": {"name", "version", "events": …}}`.
A pack with nothing playable (bad names, missing or oversized files) is «not available»; the server log says which entry
was skipped (`earcons: … skipped`).

To change the pack (another voice, another language), build the new directory, copy it over the old one and let the
phones sync. To go back, copy the previous directory back; keep it until you are happy.

## 5. What the phone does

- **Downloads** the manifest and the audio **from your server** (`GET /v1/app/earcons`, then each file), checks every file
  against the manifest's SHA-256, and keeps them on the phone. Nothing is bundled in the app: the cues are always the ones
  on your server, in your voice and your language.
- **Syncs** when the person opens the settings card and, at most every 6 hours (24 while no pack is available), in the
  background when the pill opens. The pack's `version` changes whenever a file or the manifest changes, so a new pack
  replaces the old one. A pack the server no longer offers is deleted from the phone.
- **Picks one file at random** per event, never the same twice in a row, among the files whose `when` fits the hour.
- **Plays** it like ERI's own voice, never while you or ERI are speaking, silenced under Do Not Disturb unless the person
  changed that. The audio of a cue is kept out of what is sent to the server.

## 6. Limits today, and the smallest follow-ups

Read this before promising a household of different voices or languages. Verified in `brain-assist/assist/voice/earcons.py`
and SPEC §41:

| Limit | What it means |
|---|---|
| **One pack per installation.** | A single `EARCONS_DIR`. Everyone in `EARCONS_USERS` gets the same files. There is no pack per person. |
| **One speaking voice per installation.** | `TTS_VOICE` is an instance setting. Several people on one server hear the same voice. «Your voice» means the voice of **your server**. |
| **The pack has no language.** | The manifest has events and a time of day, nothing else. The phone does not choose cues by the app's language or the answer's language. If the household speaks two languages, the cues speak the one you built. |
| **No default pack.** | A person not in `EARCONS_USERS`, or with no pack, simply gets no cues. |
| **No upload from the app or the web.** | The operator needs shell access to the server's disk. |
| **Short cues are not echo-filtered.** | Under 8 letters, the server cannot strip them from a transcript (SPEC §41.5). |

The smallest changes that would lift the first three, **not built yet**:

1. **Per-language packs** — an optional `lang` on each manifest entry (or `EARCONS_DIR/<lang>/` sub-packs) and the phone
   choosing by the language of the answer it is playing. Server and phone change; the file format stays compatible.
2. **Per-person packs** — resolve the directory by the signed-in person (`EARCONS_DIR/<user_id>/`, falling back to the
   shared one). A few lines in `earcons.py`; it only makes sense together with a per-person speaking voice.
3. **A web upload** for a pack (a zip in Settings → Instance), so nobody needs a shell on the server.

If you need one of them, open an issue with your case: they are small, but each touches the phone apps.
