# Custom wake word from the assistant name (Android)

Status: logic and unit tests merged first; the screen and the sherpa-onnx glue come in the follow-up.
Scope: Android voice (`core/assist` commonMain `...voice.wake`, `androidApp` voice settings).

## What it does

The person's assistant name (`/v1/me` -> `assistant_name`) becomes the wake word, generated **on the
phone** for the open-vocabulary KWS (sherpa-onnx zipformer gigaspeech 3.3M, English BPE):

1. `WakeWordText.normalise`: upper-case A-Z words (accents folded, hyphen = space, apostrophe dropped;
   digits and other scripts are refused with a reason).
2. `SentencePieceVocab` reads the pack's own `bpe.model` (protobuf, no dependency) and segments with the
   unigram Viterbi rule SentencePiece uses. It reproduces the pack's reference keyword lines
   («HELLO WORLD» = `▁HE LL O ▁WORLD`) and the hand-checked ERI lines.
3. `WakeWordGenerator` builds «Hey {name}» and «Ehi {name}», plus «{name}» alone only for names of
   7+ letters and 3+ tokens (a short name alone fires in any conversation that mentions it; «ERI» alone
   is refused for that reason, SPEC §178). Boost/threshold come from the phrase length class:

   | tokens | class | boost | threshold | status |
   |---|---|---|---|---|
   | 4-5 | compact | 3.0 | 0.05 | measured (SPEC §178, «Hey ERI») |
   | 6-8 | medium | 2.5 | 0.08 | starting point, to confirm in the field |
   | 9+ | long | 2.0 | 0.10 | starting point, to confirm in the field |

   Refused (clear message in the UI, IT+EN): fewer than 3 letters, more than 20, digits, characters outside
   Latin letters, a phrase under 4 tokens, a name the vocabulary cannot piece together.
4. Until the person has enrolled the custom word, `WakeWordResolver` keeps the built-in «Hey ERI». A profile
   enrolled for another name or another KWS model is stale: back to «Hey ERI» until re-enrolled.

## Enrolment

Three short takes of the wake phrase (`WakeWordEnrollment`, a pure reducer: start -> consent -> 3 good takes
-> offline analysis -> verdict; a bad take is asked again, cancel drops everything).
`WakeWordTuner` runs the KWS (injected) over the takes with settings from the class values **upwards only**
(never stricter, never outside `KwsParams` bounds 1.5-4.0 / 0.03-0.30) and keeps the strictest one that
hears all three. A setting that also fires on control audio (ambient/other speech) is skipped.
3/3 = verified, 2/3 = marginal (shown with a warning), less = failed (nothing stored, «Hey ERI» stays).

Stored: `WakeWordProfile` = name + boost + threshold + status + model id. **No audio, no embedding**; the
keyword lines are rebuilt on each device. With the opt-in switch ON it is also sent to the server
(`WakeWordProfileSync`), user-scoped, never indexed by the Brain, and reaches the person's other devices;
with it OFF nothing leaves the phone. Delete removes the phone copy and the server copy (a failed server
delete is retried before any pull, so it cannot come back). The speaker-ID profile (voice embeddings) keeps
its own enrolment and sync (`/v1/app/voice-profile`, SPEC §850.6); this feature does not touch it.

Server contract: owned by the voice server (`GET /v1/me/wake-word`, `PUT /v1/me/voice-profile`,
`docs/dev/voice-profile.md` when it lands). Until then the client runs on `LocalOnlyRemote`.

## What the unit tests prove, and what they do not

Proven by tests (`core/assist/src/commonTest/.../wake`): protobuf parsing, segmentation against the pack's
reference lines, normalisation and refusals, class values, keyword-line format, the enrolment state machine,
tuner bounds and rules, resolver fallbacks, sync/privacy rules (no upload without opt-in, delete retry).
**Not proven by any test: that the KWS actually fires on a real voice.** That is manual.

## Acceptance procedure (manual, on a phone)

Setup: KWS pack installed, invented assistant name, enrolment done in a quiet room.

1. Recall: 20 utterances of «Hey {name}» and 20 of «Ehi {name}» at normal distance, 10 of them with a TV or
   radio at conversation level. Record hits. Target: >= 14/20 quiet, >= 10/20 with noise (the built-in
   «Ehi ERI» is ~1/3, SPEC §178.3). Below that, the word is reported as failed in the notes, not shipped as default.
2. False alarms: leave the service on for 8 h of a normal day (TV, calls, family talk) with the phone on
   the desk; count activations. Target: <= 2 per hour (the measured ceiling for the built-in words). Also
   read 20 sentences containing the bare name and near-misses (rhymes) and count.
3. Another speaker: have a second person say the phrase; note whether it fires (expected: yes, the KWS is
   not speaker-checked; the speaker-ID gate is separate).
4. Cross-device: enrol with the opt-in ON on phone A, sign in on phone B: the word is active on B without
   a new enrolment. Switch the opt-in OFF, delete on A: B loses it at its next pull.
5. Rename: change the assistant name; the app must fall back to «Hey ERI» until the person enrols again.
6. Record results with the commit and phone model in this file's history; do not paste voice data.
