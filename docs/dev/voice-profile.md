# Voice profile and custom wake word (server contract)

Status: contract for the clients (Android now, iOS and desktop later). The server half lives in
`brain-assist` (`assist/voice/`). The speaker part already exists as `/v1/app/voice-profile` (SPEC §850.6) and
keeps working unchanged; this page adds the wake-word half, the one document that carries both, and the
generator that turns an assistant name into keyword lines.

## Why

Each person names their own assistant (`assistant_name`, see `/v1/me`). The phone listens for the wake word
with an open-vocabulary keyword spotter (sherpa-onnx KWS, zipformer gigaspeech 3.3M, pack id `kws-wake-word`,
SPEC §178), so a new name needs no new model: it needs keyword lines, which the server generates from the name.
The person can also record a few short samples saying the name; those and the speaker profile are stored per
person and fetched by every device of that person.

## What is private about it

* Biometric data. Belongs to ONE authenticated person (`user_id` of the token); there is no id in any URL,
  no admin route, no listing. A work-space or shared-folder principal gets `403 voice_profile.personal_only`.
* Opt-in: a write that carries samples, and a speaker profile, needs `consentAt > 0` (epoch ms of the person's consent on the device).
* Device tokens only: reading or writing the profile (voiceprint and raw wake-word recordings) needs the person's own app token (`app-...` or a registered approver phone). Other tokens of the same person and web logins get `403 voice_profile.device_only`.
  Nothing is stored without it.
* Encrypted at rest (AES-256-GCM, the key ring of the MCP and vault secrets, `MCP_SECRET_KEY[_FILE]`), bound to
  the user id as AAD. No key means `503 voice_profile.no_key`: fail closed.
* Never logged (one audit line per write or delete: user id and counts), never indexed in the Brain, never sent
  to a model, never part of search or RAG.
* Not in the data export unless the export asks for it (`include_voice`); always removed by the erase flow.
* `DELETE` is final (rows removed, pages overwritten).

## Endpoints

All of them need a bearer token. All JSON. Errors use the usual `{"error": {"code", "message"}}`.

### `GET /v1/me/wake-word`

The keyword spec for the caller's assistant name. Query: `name` (optional, a candidate name to preview before
saving it: validated like the stored one).

```json
{
  "generator": 1,
  "source": "custom",
  "name": "Nova",
  "label": "Hey Nova",
  "keywords": "▁HE Y ▁NO V A :2.5 #0.10 @NOVA\n▁E H I ▁NO V A :2.5 #0.10 @NOVA",
  "lines": [
    {"phrase": "hey nova", "tokens": "▁HE Y ▁NO V A", "boost": 2.5, "threshold": 0.10}
  ],
  "skipped": [{"phrase": "nova", "reason": "too_short"}],
  "enrolled": false,
  "profileVersion": 0,
  "pack": {"id": "kws-wake-word", "bpeSha256": "<sha256 of the bpe.model the tokens were made with>"},
  "fallback": {"id": "eri", "label": "Hey ERI"}
}
```

* `keywords` is exactly what the client writes to the spotter's keywords file (one phrase per line,
  `tokens :boost #threshold @TAG`), the same format as `WakeWordSpec.keywords`; `label` is what the person has
  to say (shown in the UI). Map it to `WakeWordSpec(id = "custom", label, keywords)`.
* `source: "default"` (the assistant is called ERI, the platform name): `keywords` is `null`, the client keeps
  its built-in `Hey ERI` lines. A client also keeps `Hey ERI` listening until the custom word is enrolled
  (`enrolled` is true when the person has an enrolment recorded for exactly this name; the client decides when to
  switch from the fallback).
* When the person has an enrolment (see below) its `extraLines` are appended and its `tuning` replaces the
  default boost and threshold.
* ETag on the response; `If-None-Match` gives `304`.
* The spec is generated, not stored: change the name and the next call returns the new lines.
* Experimental: the clients show the experimental badge and the test button. The English model hears Italian
  names in several ways; the generator only produces the literal spelling, enrolment can add what the device
  heard.

### Keyword generator (server side)

Input: the cleaned assistant name. Phrases built from it: `hey {name}`, `ehi {name}`, and `{name}` alone.

1. Name to uppercase ASCII: NFKD, marks dropped, anything that is not a letter, digit, space or apostrophe
   removed (apostrophe dropped), spaces collapsed.
2. Each phrase is tokenised with the sentencepiece vocabulary of the KWS pack (`bpe.model`, 500 pieces; the model
   is a unigram one, in spite of the file name): the split into pieces with the best total score (Viterbi), a
   word-start marker `▁` before each word. The vocabulary ships with the server as
   `assist/voice/kws_bpe_gigaspeech.json` (pieces and scores copied from the pack, Apache-2.0, sha256 of the
   source in the file) so nothing is downloaded at runtime. A test compares the output with sentencepiece
   when it is installed.
3. Length class by the number of pieces of the NAME part (without the greeting, a lone `▁` not counted):

   | class | name pieces | boost | threshold |
   |---|---|---|---|
   | short | 1 to 2 | 3.0 | 0.05 |
   | medium | 3 to 4 | 2.5 | 0.10 |
   | long | 5 or more | 2.0 | 0.15 |

   Short is the pair measured for the ERI phrases (SPEC §178.3). The other two are starting values (longer
   phrases are more distinctive, so less push and a stricter threshold): not measured, hence the experimental
   badge.
4. The bare `{name}` line is emitted only for the long class. A name of one or two pieces fires on common
   words (SPEC §178.2 measured it for ERI), so it is listed in `skipped` with `reason: "too_short"`.
5. A name with a character the vocabulary cannot spell after step 1 (it has letters and the apostrophe, no
   digits) produces no lines (`422 wake_word.unspellable`); an unacceptable name given as `?name=` is
   `422 wake_word.name`.
6. The tag after `@` is the name uppercased with non-alphanumerics turned into `_`.

### `GET /v1/me/voice-profile`

The person's whole profile, one document for all devices.

```json
{
  "version": 7,
  "updatedAt": 1766650000000,
  "speaker": { "modelId": "…", "consentAt": 1, "dim": 192, "centroids": [ … ] },
  "wakeWord": {
    "name": "Nova",
    "consentAt": 1766650000000,
    "samples": [
      {"id": "s1", "contentType": "audio/wav", "durationMs": 1200, "createdAt": 1766650000000, "data": "<base64>"}
    ],
    "tuning": {"boost": 2.5, "threshold": 0.1},
    "extraLines": ["▁HE Y ▁NO V A"]
  }
}
```

* `wakeName` (added later, clients that do not know it ignore it): `{"current": "Luna", "enrolled": "Nova",
  "stale": true}`. `current` is the assistant name now, `enrolled` the name the stored `wakeWord` was recorded for
  (`null` without one), `stale` is true when they differ: the person renamed the assistant and must record the
  wake word again (until then the client keeps `Hey ERI`). It is computed on every response, not stored; the
  `version` and the ETag do not move with a rename, so a device that holds a cached copy compares its
  `wakeWord.name` with the name from `/v1/me`, or asks `GET /v1/me/wake-word` (`enrolled`).
* `speaker` is the existing profile of `/v1/app/voice-profile` (same fields and merge rule); `null` when none.
  `wakeWord` is `null` when none. Either one may be missing: `404 voice_profile.none` only when both are.
* `version` is a counter of the person's profile: it goes up by one on every change of either half, by this API or
  by `/v1/app/voice-profile`. The response carries `ETag: "v7"`.
* **Distribution.** A device keeps the `version` it has. To check: `GET` with `If-None-Match: "v7"` (or
  `?since=7`): `304` when nothing changed, the full document otherwise. A `404` also carries `X-Voice-Profile-Version`. After a `DELETE` the version still goes
  up, so a device that sees `404` with `X-Voice-Profile-Version: 8` (higher than its own) knows to drop its local
  copy.
* The server never decodes the samples. Devices decide what to do with them.

### `PUT /v1/me/voice-profile`

Body (every key optional, only those present are touched):

```json
{ "speaker": { … }, "replaceSpeaker": false, "wakeWord": { … } | null }
```

* `speaker`: merged with the stored one by the rule of §850.6; `replaceSpeaker: true` replaces it whole;
  `null` removes it.
* `wakeWord`: replaces the stored enrolment whole; `null` removes it.
* `If-Match: "v7"` is required once a profile exists (`428 voice_profile.if_match_required`; `*` means «whatever is there»); `412 voice_profile.version` when the stored version moved on
  (the client fetches, merges and retries).
* Answers with the new document and `ETag`.

Caps (a request over any of them gets `413` or `422` with a stable code):

| thing | cap | code |
|---|---|---|
| request body | 2 MiB | `voice_profile.too_large` |
| samples | 8, each at most 192 KiB decoded, together at most 1 MiB | `voice_profile.samples` |
| sample content type | `audio/wav`, `audio/x-wav`, `audio/flac`, `audio/ogg`, `audio/opus`, `audio/webm`, `audio/mp4`, `audio/aac` | `voice_profile.content_type` |
| sample duration | 200 to 10000 ms | `voice_profile.samples` |
| `extraLines` | 16 lines, token characters only (`▁`, A-Z, 0-9, apostrophe, spaces), at most 120 chars | `voice_profile.lines` |
| `tuning` | boost 0.5 to 6.0, threshold 0.01 to 0.5 | `voice_profile.tuning` |
| `wakeWord.name` | the assistant-name rules (1 to 24 chars) | `voice_profile.name` |
| consent | `consentAt` greater than 0 | `voice_profile.consent` |

### `DELETE /v1/me/voice-profile`

Removes both halves. `{"deleted": true, "version": 8}`; when there was nothing, `deleted` is false and the
version does not move.

## Erase and export

* Erase (`/v1/internal/erase`, GDPR art. 17) removes every table that carries the person's `user_id`; the new
  tables do. `tests/test_voice_wake_profile.py` proves it.
* Export (`/v1/internal/export`) leaves the voice tables out unless `include_voice: true` is sent; the encrypted
  blobs are then listed like any other cell (sized, not decoded).

## STT vocabulary

The STT context sentence of Italian turns names the assistant. It now uses the person's assistant name
(`stt_prompt_for(person)`), falling back to the instance name. A custom `STT_PROMPT` still wins verbatim. The
on-device offline prompt keeps its `%1$s` placeholder.

## Not in this page

TTS voice names are unchanged. The Android keyword spotter UI, enrolment recording and the test button belong to
the client work.
