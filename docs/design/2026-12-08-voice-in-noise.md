# Voice in noisy rooms: knowing the user's voice

Status: phases 0-1 implemented behind a flag (SPEC §850); phases 2-3 and the extensions are design only. Date: 2026-12-08.

## Implementation status and numbers (2026-12-08)

Built (SPEC §850): the near-field fix (phase 0, on for everyone); the **speaker gate** (phase 1: `SpeakerGate` in commonMain, three uses in
`AssistVoiceSession`, off by default; wired in ERI Brain's pill, not yet in ERI Chat's voice or dictation); multilingual guided **enrollment** with
per-user, consent-gated, embeddings-only profiles; the **settings card**; the **test-session recorder** and `scripts/voice-eval/` for tonight's recordings
(guide: `docs/operate/voice-test-recordings.md`). Lock-screen use: built in a follow-up (SPEC §850.5). Not built: home devices, denoise, extraction.

**Model choice** (all runnable with sherpa-onnx 1.13.8, which the app already links; sizes and times measured on this server, a desktop i7-14700K,
ONNX Runtime CPU, **1 thread**; a phone is several times slower, so the app logs the real wall and CPU ms per window):

| Model (sherpa-onnx release file) | File | Dim | 0.5 s / 1 s / 1.5 s window | Licence of the weights |
|---|---|---|---|---|
| **WeSpeaker CAM++ (VoxCeleb) `wespeaker_en_voxceleb_CAM++`** (chosen) | 28 MB | 512 | 7 / 11 / 15 ms | CC BY 4.0 (WeSpeaker: VoxCeleb models follow the dataset licence) |
| 3D-Speaker CAM++ `…campplus_sv_en_voxceleb_16k` | 28 MB | 512 | 7 / 11 / 15 ms | not stated by 3D-Speaker (ModelScope pages) |
| WeSpeaker ResNet34-LM `wespeaker_en_voxceleb_resnet34_LM` | 25 MB | 256 | 15 / 28 / 42 ms | CC BY 4.0 (as above) |
| 3D-Speaker ERes2Net `…eres2net_sv_en_voxceleb_16k` | 25 MB | 192 | 15 / 28 / 40 ms | not stated |
| NeMo TitaNet-small `nemo_en_titanet_small` | 38 MB | 192 | 5 / 9 / 13 ms | not verified for the small model (TitaNet-Large is CC BY 4.0) |

Why this one: half the cost of the ResNet/ERes2Net models for the same size, a stated licence (CC BY 4.0, attribution given in the settings
card and the model note), and it is the **non-LM** variant (WeSpeaker says LM fine-tuning is meant for audio longer than about 3 s; ours are ≤ 1.5 s).
TitaNet-small is faster, but its licence is not verified. Published accuracy: 3D-Speaker lists CAM++ at 7.2 M parameters and 0.65 % EER on
VoxCeleb1-O for its own Mandarin-trained model, and NVIDIA lists TitaNet-Large at 0.66 % (CC BY 4.0, ~23 M parameters); WeSpeaker's own EER
table for the VoxCeleb CAM++ was not retrievable, and a three-speaker separation test on Chinese clips is not evidence of accuracy, so
**the real accuracy is measured tonight on the owner's recordings**. Multilingual: VoxCeleb is celebrities of many nationalities but mostly English
speech; the VoxBlink2-trained WeSpeaker models are multilingual but are not in sherpa-onnx's ONNX set. The profile stores the model id so
the model can be swapped. Ready-made personal-VAD / speaker-gated endpointing: none open and usable was found (Google's paper has no public
weights), so the gate is built from a verification model plus our own endpointer.

**Latency design (no added time to the dialogue).** The verifier never runs on the audio loop: `onFrame` copies a 1 KB frame into a ring buffer;
a snapshot of the last 1 s goes to a conflated single worker only while someone speaks, at most every 192 ms; decisions read the last published
score and treat a missing, stale (> 640 ms) or in-between score as "unknown = as before". So the time to the first sound of the answer is
unchanged by construction: nothing in the path to `audio_end` waits for the gate. Cost: at 11 ms per 1 s window on the desktop CPU the worker is
busy about 6 % of one core while speech is present (11 ms / 192 ms), and zero in silence; on a phone expect several times that: measure with the
test log (`speaker: n windows, wall X ms, cpu Y ms per window`). One ONNX thread, no GPU/NNAPI.

## Problem

In a noisy room the voice assistant (ERI Pillola, dictation, ERI Chat voice) kept
listening, interrupted itself and did not process the answer. Echo handling and
barge-in work well in a quiet room; the failure is *other voices and background
noise that Silero VAD calls speech*.

## Diagnosis: where noise decides things today

All turn logic runs **on the phone** (commonMain, shared with iOS). The server only
sees the audio the phone chose to send, so a server-side fix cannot stop a turn from
staying open or from being interrupted. Every decision below uses one signal: Silero's
yes/no per 32 ms frame (`AssistVoiceSession.kt:994`), plus a **loudness** proxy for
"who is near the microphone".

| # | What happens | Where | Why noise breaks it |
|---|---|---|---|
| 1 | A turn **opens** on any "voice" | `AssistVoiceSession.kt:1034` (`val opens = ... else speech`), `EndpointerConfig.speechStartMs = 96` (`Endpointer.kt:16`), follow-up 160 ms (`AssistVoiceSession.kt:96`) | No near-field check at all when opening: a neighbour's sentence, a TV line, a waiter opens a turn. `SpeechEvidence` then discards it only if the turn has < 192 ms of strong voice (`:103`). |
| 2 | A turn **does not close** | `AssistVoiceSession.kt:1043` (`nearField.onFrame`), `NearFieldGate.kt:32-33` (`dropDb = 20`, `warmupFrames = 6`) | The user's level is estimated from the first 6 voice frames, whoever they are: if a louder voice is in those 192 ms the estimate is wrong. Voices within 20 dB of the estimate (a bar at arm's length, a TV, someone beside the user) count as the user, so `silenceRun` never reaches 640 ms (`Endpointer.kt:22`) and the turn runs until `maxUtteranceMs = 20 s` (`Endpointer.kt:24`). The user who speaks softer than their estimate (quiet voice in a loud place) is the one who gets *dropped*. |
| 3 | ERI **interrupts itself** / is interrupted by others | `AssistVoiceSession.kt:1057` (`bargeGate.onFrame(speech && nearField.isNear(db), ...)`), `BargeInGate.kt` (320 ms; 560 ms while playing, margin 0.18 over the echo) | Barge-in asks "is it voice, louder than the echo, near enough in level". Any loud nearby talker satisfies all three. Server side, `audio_start` cancels the running answer at once (`ws.py:1076`, "talking over ERI is an implicit barge-in"). |
| 4 | Turn discarded or Whisper invents text | `SpeechEvidence.kt` (floor + 10 dB), `stt_filter.py` | Already defends against *noise*; cannot tell *another person's speech* from the user's. |

Echo: `AndroidAudio.kt:50-80` uses `VOICE_COMMUNICATION` with the platform
`AcousticEchoCanceler` and `NoiseSuppressor` when available; the platform suppressor is
tuned for stationary noise, not babble. This is fine as the first layer and is not
what fails.

Root cause in one line: **the system has no notion of *whose* voice it is**. Level is a
weak stand-in that works when the user is the loudest and closest thing in the room.

ERI Chat's voice (`app-chat/.../ChatVoice.kt`) and ERI Pillola share these classes
(`BargeInGate`, `Endpointer`), so one fix covers both. Dictation has its own turn logic
(`Dictation.kt`, `ServerLiveDictation.kt`); check it separately in phase 1.

## What the research says (primary sources)

- **Personal VAD** (Google, Ding et al., arXiv:1908.04284; v2 arXiv:2204.03793): a frame
  VAD conditioned on an enrolled speaker's embedding outputs
  {non-speech, target speech, non-target speech}. A 130 KB model beat a normal VAD
  cascaded with a speaker-verification model; the embedding-conditioned variant avoids
  running verification at inference. No open pretrained model of it was found, so we
  would have to train one: not a phase-1 job.
- **Speaker verification as a gate** (WeSpeaker, 3D-Speaker/CAM++, NeMo TitaNet): small
  ONNX embedding extractors; sherpa-onnx ships them as pretrained models and an API for
  extractor + manager. CAM++ was trained on 3 s crops (arXiv:2303.00332). sherpa-onnx
  1.13.8 is **already linked in the Android app** (`androidApp/build.gradle.kts:31`,
  with its own ONNX Runtime), so a gate adds a model file, not a native library.
  *Check before building:* the Kotlin classes for the extractor are present in that
  AAR, and the model's licence (WeSpeaker/3D-Speaker models are published with
  their own terms; confirm per file).
- **Target speaker extraction** (VoxLock, arXiv:2610.40727, the model SoloVoice uses):
  27.3 M parameters; 74 MB (int8) up to 94 MB (fp32); **24 ms algorithmic latency**;
  on a desktop CPU one thread is used at ~61-77 % (real-time factor 0.61-1.10
  depending on chunk size), so on a phone that is also running Silero, Parakeet and the
  call it is a heavy load. Reference sample: about 3 s (it can also take the first
  seconds of the call: "no enrollment step"). Self-reported WER on a noisy benchmark:
  4.95 % against 23.21 % unprocessed; 10.1 % on AMI meetings. Trained on LibriSpeech and
  AMI (English). Model card says Apache-2.0, but it is fine-tuned from the REAL-TSE/WeSep
  BSRNN baseline, whose checkpoint is reported to have no standalone licence: **do not
  ship it before checking the upstream terms.** Extraction artifacts can hurt
  the transcript more than the noise they remove; it needs our own WER test in Italian.
- **Denoise**: GTCRN (48 K parameters, 33 MMACs/s, ICASSP 2024, beats RNNoise in its
  paper) is supported by sherpa-onnx (pretrained `gtcrn_simple`). Denoise helps with
  stationary noise; it does not remove a neighbour's voice.
- **Turn detection**: Pipecat Smart Turn v3 (BSD-2, 8 MB int8, Whisper-tiny encoder,
  ~12 ms CPU per third-party measurement) predicts whether the speaker is done from the
  audio. It would shorten the wait on quiet end-of-sentence, but it does not know
  whose voice it hears either; useful later, not the fix for this problem.
- **Enrollment**: evidence is mixed on the number of enrollment clips (several papers
  show EER falling from 1 to 5 clips; one 2026 paper found a single reference best with
  its cross-encoder back-end). Practical rule from the sources: at least 3 s per clip,
  several clips, and scoring on windows of 1.5-3 s. Noise-robustness thresholds were not
  found in published sources: they must be measured on our own recordings (below).

## Options compared

| | Level only (today) | Better VAD + denoise | **Speaker gate** (embedding match) | Target speaker extraction |
|---|---|---|---|---|
| Fixes #1 open on others | no | partly (stationary only) | **yes** | yes |
| Fixes #2 never closes | no | no | **yes** | yes |
| Fixes #3 barge-in by others | no | no | **yes** | yes |
| Cost on phone | none | low | **low** (extractor on a 1.5 s window every ~300 ms, only while VAD says speech) | high (60-77 % of a thread, 75 MB) |
| Risk | - | low | misses when the user is far/whispering → mitigated by multi-condition enrollment and fallback to level | artifacts, English-trained, licence unclear |
| Privacy | - | none | embedding (biometric) on device | embedding + audio processing on device |
| Where | phone | phone | **phone** | phone, or server for dictation only |

## Recommendation, in phases

**Phase 0: measure first (1-2 days, no model).** Build the test set and numbers below
and record, per voice turn, how it ended (`SPEECH_END` / `MAX_LENGTH` / discarded /
barge-in), the noise floor and the user level estimate. `AndroidAudio.kt:121` already
has a WAV-fed microphone ("headless emulator has no microphone") so noisy recordings
can be replayed through the *whole* pipeline, repeatable.

**Phase 1: speaker gate (days to a week, one client change, behind a flag, default off).**
- Enrollment in Settings → Voice (below). Store only the embeddings (a few hundred
  floats each); drop the audio after enrollment.
- On the phone, every ~320 ms while Silero says "speech", embed the last 1.5 s and take
  the best cosine score against the user's centroids; smooth over the last 3 scores.
  This becomes a `SpeakerGate` next to `NearFieldGate` and **replaces its decision in
  three places only**:
  1. turn **open** (`:1034`): require a match when the conversation is listening on its
     own (follow-up) and in noisy rooms (floor above a limit); in quiet keep today's
     behaviour so a short "sì" is never lost;
  2. turn **close** (`:1043`): a frame counts as the user's only if the gate matches (or
     the gate is not yet sure and level says near: never cut the user mid-sentence);
  3. **barge-in** (`:1057`): voice louder than the echo *and* matching.
- Fallbacks: no enrollment, model missing, or the extractor is too slow → exactly
  today's behaviour (`NearFieldGate`). A gate that cannot decide must say "yes, user",
  because cutting the user off is worse than a long turn (same rule as `NearFieldGate`).
- Adaptive thresholds: make `maxUtteranceMs` shorter when the gate says "nobody I know
  is talking" for 2 s even if Silero says voice (that is the 20 s stuck turn).
- Fix the warm-up bug independently: do not estimate the user's level from the first
  6 frames of a *noisy* turn (use the pre-roll `strong` frames, which already pass
  `SpeechEvidence`). This is small and helps even without enrollment.

**Phase 2: denoise (GTCRN via sherpa-onnx) before Silero and Whisper**, if phase 1
leaves stationary-noise problems. Measure WER before and after in Italian; denoisers
can hurt ASR.

**Phase 3: extraction (VoxLock-like), only if phase 1+2 fall short.** Likely for
server-side dictation first (the server has spare CPU/GPU), not for the phone. Needs
licence check, Italian WER test, and audio upload consent.

Not recommended now: training a Personal VAD; changing the turn detector (Smart Turn)
before the gate exists.

## Enrollment design (phase 1)

Goal: a voice profile that still matches when the person is tired, whispering,
shouting, far from the phone, in a car, or speaking another language.

### Profiles: one per person, several languages, only embeddings

- A **voice profile belongs to one person** (an ERI user, keyed by `user_id`) and is
  independent of every other user's. A household with several people has several
  profiles; the gate asks "is this *any* consenting enrolled person?" and, in the same
  pass, "who?" (the best-scoring profile above the threshold). In phase 1 a
  phone only needs its owner's profile; the data model allows more (see Extensions).
- A profile holds a list of **centroids**, each tagged `{language?, condition}`
  (`condition` ∈ normal, quiet, loud, far, noisy), plus their mean. Matching = best
  cosine over the centroids. Only the numeric embeddings (a few hundred floats each),
  the tags, the model id/version and the dates are stored. **The enrollment audio is
  never stored**: it is embedded in memory and dropped.
- **Several languages**: the person enrolls the languages they actually use with ERI
  (it, en, fr are the server's supported UI languages today, `lang.py` `SUPPORTED`; the
  list follows i18n as it grows).
- **Improvable over time**: "Add a recording" at any time (more centroids; the oldest
  of the same tag is replaced past a cap of ~4 per tag); a re-enroll button; a model
  change (new embedding model version) invalidates the profile and asks to re-enroll,
  because embeddings of different models are not comparable.
- Optional, off by default: refresh the *normal* centroid from turns the person did not
  correct, only when the match score is high (a safe margin above the threshold), with a
  cap, so a wrong accept can never drag the profile towards another voice.

### Text-independent: any speech works, a script just makes it easy

The models considered (WeSpeaker, 3D-Speaker CAM++, NeMo TitaNet) are trained for
**text-independent** speaker verification on VoxCeleb-style speech: the comparison is
about the voice, not the words. So:

- For a language **with a script** below, the app offers it as a guided reading.
- For **any other language** (or if the person prefers), "speak freely for 20 s"
  (describe your day) is equally valid, with the same condition steps.
- Cross-language: a 2026 study of 18 embedding models on Cantonese-English bilinguals
  (arXiv:2611.05384) reports that their cross-language similarity behaves much like human
  listeners' (shared acoustic cues dominate), but gives no error rates. We therefore
  **do not assume** an Italian enrollment works for French speech: the plan enrolls each
  used language (cheap: one minute) and the test plan measures cross-language
  false-reject rate before deciding if a short top-up is enough.
  (Check in the model cards that the chosen model is the text-independent one.)

### Guided steps (the same for every language)

Each step shows the condition, a one-line instruction and a live check (too quiet, too
noisy, clipped, too short → "again"):

| Step | Condition | Instruction |
|---|---|---|
| 1 | normal | Read the script at your usual voice, phone at about 30 cm |
| 2 | quiet | Read it quietly, as in a library or at night |
| 3 | loud | Read it clearly and louder, as across a room |
| 4 | far | Put the phone on a table, about 1 m away, and read it as you would in the car or the kitchen |
| 5 | noisy (optional) | Read it with a TV or radio on at low volume; skipped if the room is silent |

The **first** language does the five steps (about 1 minute). Each **additional**
language does steps 1-3 (about 40 s) and may skip 4-5; the tags keep them apart so the
accuracy per language can be seen in the self-test. Reject a take if the SNR is below
about 15 dB (except step 5, where it is expected to be lower), if it clips, or if it is
shorter than 8 s of voiced audio; a CAM++-style extractor works on 1.5-3 s windows
(it was trained on 3 s crops), so each step yields several windows.

### Reading scripts

Each script is short, split into three sentences (A, B, C) so it can be read in one go
or one sentence at a time; roughly 12 s at a normal pace. They are phonetically varied
(plosives, fricatives, nasals, vowels, double consonants, language-specific sounds) and
contain nothing personal.

**Italian (it)**
- A. «Ciao ERI, sono io. Oggi vorrei sapere se piove a Torino, quanto costa un biglietto per Lione e che cosa devo comprare per la cena: zucchero, aglio, funghi e un bel mazzo di basilico.»
- B. «Ricordami che giovedì alle quattro e mezza ho un appuntamento con il dottore,»
- C. «e che i miei figli escono da scuola prima del solito.»

**English (en)**
- A. «Hey ERI, it's me. Today I'd like to know whether it will rain in Turin, how much a ticket to Lyon costs, and what to buy for dinner: sugar, garlic, mushrooms and a nice bunch of basil.»
- B. «Remind me that on Thursday at half past four I have an appointment with the doctor,»
- C. «and that my children finish school earlier than usual.»

**French (fr)**
- A. «Salut ERI, c'est moi. Aujourd'hui je voudrais savoir s'il va pleuvoir à Turin, combien coûte un billet pour Lyon et ce qu'il faut acheter pour le dîner : du sucre, de l'ail, des champignons et un beau bouquet de basilic.»
- B. «Rappelle-moi que jeudi à seize heures trente j'ai rendez-vous chez le médecin,»
- C. «et que mes enfants sortent de l'école plus tôt que d'habitude.»

Other languages: free speech (any 20 s), or a script added to the i18n catalogue with the
same three-sentence shape. Scripts live with the other translatable texts, not in code
paths, so adding a language is a text change.

The wake word and common commands are short (1-2 s): verification on a 1.5 s window is
the realistic regime, which is why the gate needs a smoothed score and a fallback, not a
hard cut.

## Privacy and settings

- A voice embedding is **biometric data** (special category under GDPR art. 9) and
  needs **explicit, separate consent** before the first recording, in plain words: what
  is stored (numbers, not audio), where (the device, or the user's own ERI server
  if they choose to share a profile across their own devices), what it is used for, and
  how to delete it. Consent can be withdrawn at any time; withdrawing deletes it.
- It is **never sent to a third party**, never logged, never in diagnostics, crash
  reports or exported settings; tests must check that nothing derived from it
  appears there. The profile is one per person on all their devices: it is kept on their
  own ERI server (encrypted at rest, only the caller's own profile is ever served) and cached on
  each device (decided 2026-12-08, SPEC §850.6); the same delete action removes it everywhere.
- Settings → Voice → «Riconoscimento della mia voce» (off by default): status per
  language and condition, add a recording, re-do, **delete my voice profile**,
  sensitivity (Standard / Strict), "use only when it is noisy" (default on). One shared
  setting for ERI Pillola, Chat and dictation (components developed once, reused).
- **Ownership: the profile belongs to the user (`user_id`), and to nobody else.** Every
  user (including every member of a household) has an **independent** profile. No other
  user, **not even an admin**, can read, export, replace or delete it; the API takes the
  `user_id` from the authenticated session, never from a parameter, and there is no
  admin override. Each person manages only their own: record, add a language or
  condition, delete. Admin tools must not list profiles or their contents (at most a
  non-identifying "enabled / not enabled" for support, and even that only if the user
  agrees). Deleting an account deletes its profile.
- **Who-is-speaking compares only against consenting users.** A household "who" match
  (extension (b)) runs against the profiles of users who have **given consent**, and
  only for the purposes they accepted; a user who never enrolled, or who withdrew
  consent, is simply not in the comparison set (the voice is "unknown"/guest). A
  profile is never used to identify someone who did not enroll it.
- Tests (when code exists): another user's token and an admin token get 403/404 on read
  and delete of someone else's profile; the consent flag removes the profile from
  the match set at once; deletion leaves no residue in backups' restore path
  (documented retention).
- A server-side extractor (phase 3) would need a separate opt-in, since audio would
  leave the phone.

## Extensions (designed for, not built here)

The gate's output is a *score and an identity* ("profile P, 0.71"), not a boolean, and
the enrollment data model is per user. That is what makes these possible later.

### (a) Using ERI with the phone locked

Today a locked phone can do nothing. With a recognised voice it can do the everyday
things, like Siri: **the point is to unlock use, not to add friction.** Anything with
consequences still asks the person to unlock, same as today.

| Level | Locked, voice recognised | Locked, voice not recognised | Unlocked |
|---|---|---|---|
| **Low risk**: questions, web search, weather, timers, reminders, music, low-risk home controls (lights, thermostat) | answers | answers only what needs no identity (time, weather, a timer) | answers |
| **Personal data**: calendar details, notes, memories, contacts, files | asks to unlock | no | answers |
| **Acts or sends**: mail, messages, payments, calls, deleting, purchases | asks to unlock | no | answers (with ERI's usual confirmations) |
| **Door/security** (locks, alarm, garage) | asks to unlock | no | asks to confirm |

- **User-configurable:** the table is a setting (Settings → Voice → «Da bloccato»). The
  defaults are the table above; each row (or tool category) can be moved by the person:
  e.g. someone may allow calendar reading from the lock screen, or turn the whole thing
  off. One simple rule keeps it safe by default: *a tool only runs locked if its category
  is set to "locked ok"*; categories not listed ask to unlock.
- **Where the policy lives:** in the server's tool permission layer (each tool already has
  a category), not in the gate. The gate only says "recognised user U, score S"; the
  policy decides what U may do locked. Same policy for the phone lock screen and for home
  devices.
- **A line on risk:** a voice can be imitated (recording, AI clone). That is why the
  sensitive rows always ask for the unlock whatever the score, and why this is off by
  default. It is still a large improvement over a locked phone that does nothing.
- Android's own locked-state rules still apply; this does not bypass them. A short line
  in the history ("answered from the lock screen") keeps it visible.

### (b) Home devices (e.g. a smart speaker) and who is speaking

Today a typical home speaker accepts anyone in earshot and does not know who is
speaking. Just recognising the household's voices is already a better position.

| Who is speaking | What ERI does on the shared device |
|---|---|
| **Recognised household member** | their own memory, calendar and permissions, at the "locked, recognised" level of the table above (so low-risk things now; personal data and actions need the phone unlocked or a confirmation on it) |
| **Not recognised / guest** | guest level: general questions, weather, timers, music, shared home controls; **no personal data**, no mail/messages/payments/doors |
| **Unsure** (low or borderline score) | treated as guest; ERI can ask "who's asking?" |

- Matching runs against the profiles of the household's **consenting** users only (see
  ownership above). The device has no ERI runtime, so its audio goes to the user's own
  server, which extracts the embedding from audio that already arrives for
  transcription, compares it, and drops the audio as usual. The consent screen says so:
  for this use the profile is stored on the server, still owned and deletable only by its
  user.
- Children, twins and relatives with similar voices are the hard case: they come out
  as "unsure" more often, and the table makes that harmless (guest level). The history
  shows who ERI believed was speaking, so a wrong attribution is visible and
  correctable.

### Data model fit

`VoiceProfile {user_id, model_id, centroids[{lang, condition, vector, added_at}],
consent_at}` per user; the gate API `match(window) -> (user_id | none, score)`; the table
above is per-user policy data (`locked_policy {category: locked_ok | unlock | never}`).
Phase 1 only reads the owner's profile; (a) adds the policy to the server's tool
permission layer; (b) adds server-side matching against several consenting profiles. No
change to the profile format is needed for either.

## How we measure (before and after)

Test set (record once, reuse): the user's own utterances (30 mixed lengths: short
commands, a long question, a quiet one, a loud one) and noise tracks: café babble,
TV speech, two people talking beside the phone, car cabin, kitchen extractor. Mix at
SNR 20 / 10 / 5 / 0 dB, and play real rooms through the speaker for a few runs.

Metrics per scenario (replayed through the whole pipeline via the WAV microphone):

1. **Missed turns**: user spoke, no answer within 8 s (target: < 3 % at 10 dB).
2. **False turns**: an answer to nobody (per minute of background-only audio).
3. **Stuck turns**: turns closed by `MAX_LENGTH` (20 s) (target: ~0).
4. **End-of-turn latency**: speech end to `audio_end` (today ~640 ms).
5. **False barge-ins** per minute of ERI speaking with background voices; and missed
   real barge-ins.
6. **WER** of the transcript against the script (Whisper), before/after any denoise.
7. Gate quality: false accept / false reject at the chosen threshold per condition
   (whisper, normal, loud, far) **and per language**, including enroll-in-one-language,
   speak-in-another (to decide whether each language needs its own enrollment).
8. Cost: CPU % and battery per hour of continuous listening on the test phone; extractor
   time per window.

Procedure: baseline today's build → add phase-0 logging → record the set → phase 1 behind
the flag → rerun → compare; choose the threshold from the whisper/normal/loud/far
distributions plus the "other voices" tracks, per phone, with a conservative default.

## What we need from the owner

1. 20-30 minutes of recordings: the owner's voice in the situations that failed yesterday (the
   noisy room) plus 5 minutes of that room without them speaking.
2. Agreement on the enrollment flow (four takes) and the privacy wording above.
3. Which phone is the reference for CPU/battery numbers.
4. Which languages to enroll first for the tests (it, en, fr scripts are ready), and a
   second voice (another household member, with their consent) to test false accepts.
