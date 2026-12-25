# Custom wake word from the assistant name (Android)

Status: generator, enrolment screen and real server sync in place (contract: `docs/dev/voice-profile.md`).
Scope: Android voice (`core/assist` commonMain `...voice.wake`, `androidApp` voice settings).

## What it does

The person's assistant name (`/v1/me` -> `assistant_name`) becomes the wake word, generated **on the
phone** for the open-vocabulary KWS (sherpa-onnx zipformer gigaspeech 3.3M, English BPE):

1. `WakeWordText.normalise`: upper-case A-Z words (accents folded, hyphen = space, apostrophe dropped;
   digits and other scripts are refused with a reason).
2. `SentencePieceVocab` reads the pack's own `bpe.model` (protobuf, no dependency) and segments with the
   unigram Viterbi rule SentencePiece uses. It reproduces the pack's reference keyword lines
   («HELLO WORLD» = `▁HE LL O ▁WORLD`) and the hand-checked ERI lines.
3. `WakeWordGenerator` builds «Hey {name}», «Ehi {name}» and, for the long class only, «{name}» alone (a short
   name alone fires in any conversation that mentions it; «ERI» alone is refused, SPEC §178).

   **Single source of truth: the server generator** (`brain-assist/assist/voice/wake_word.py`, `CLASSES`,
   `GET /v1/me/wake-word`). The phone uses the server's lines when it has them (cached, only for the current
   name, an enrolled person, and when the server's `pack.bpeSha256` equals the sha256 of the phone's own
   `bpe.model`), and this local generator otherwise (offline, not yet synced, no opt-in). The two must agree:
   `WakeWordGeneratorTest.matchesTheServerGeneratorForFixedNames` pins the local output to server output.
   Class by pieces of the NAME (a lone `▁` not counted):

   | name pieces | class | boost | threshold | status |
   |---|---|---|---|---|
   | 1-2 | short | 3.0 | 0.05 | measured (SPEC §178, «ERI») |
   | 3-4 | medium | 2.5 | 0.10 | starting point, to confirm in the field |
   | 5+ | long | 2.0 | 0.15 | starting point, to confirm in the field |

   (An earlier local draft classed by whole-phrase length with 2.5/0.08 and 2.0/0.10: superseded.)
   Client-side guard only for enrolment: fewer than 3 letters, more than 20, digits, characters outside Latin
   letters, or a name the vocabulary cannot piece together are refused with a message.
4. Until the person has enrolled the custom word, `WakeWordResolver` keeps the built-in «Hey ERI». A profile
   enrolled for another name or another KWS model is stale: back to «Hey ERI» until re-enrolled.

## Enrolment

Three short takes of the wake phrase (`WakeWordEnrollment`, a pure reducer: start -> consent -> 3 good takes
-> offline analysis -> verdict; a bad take is asked again, cancel drops everything).
`WakeWordTuner` runs the KWS (injected) over the takes with settings from the class values **upwards only**
(never stricter, never outside `KwsParams` bounds 1.5-4.0 / 0.03-0.30) and keeps the strictest one that
hears all three. A setting that also fires on control audio (ambient/other speech) is skipped.
3/3 = verified, 2/3 = marginal (shown with a warning), less = failed (nothing stored, «Hey ERI» stays).

Stored on the phone: `WakeWordProfile` = name + boost + threshold + status. On the server it is the
`wakeWord` half of the voice-profile document: `name`, `consentAt` (the enrolment time), `tuning`, and
**no samples** (this client never uploads audio; `extraLines` stay empty). Only that half is written
(`PUT /v1/me/voice-profile` with just `wakeWord`; the speaker half is not named, so it is untouched).
With the opt-in switch ON (`WakeWordProfileSync`):
- writes carry `If-Match: "v<n>"`; on `412 voice_profile.version` the newer enrolment (by `consentAt`) wins:
  theirs replaces ours, or ours is re-sent once on the fresh version;
- the app follows the server at start, after login or profile switch and every 10 minutes with
  `?since=<known version>` (304 = nothing to do); a counter that moved on with no wake-word half means it was
  deleted on another device, and the local copy goes too;
- delete sends `{"wakeWord": null}` (not `DELETE /v1/me/voice-profile`, which would also remove the speaker
  half); a failed delete is remembered and retried before any pull, so it cannot come back.
With it OFF nothing leaves the phone. The speaker-ID profile keeps its own enrolment and sync
(`/v1/app/voice-profile`, SPEC §850.6).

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
