## 41. Earcons — voice cues of the assistant pill (2026-10-13, branch `feat/assist-earcons`)

The Assist pill (Android `VoiceInteractionSession`, `AssistMode.OVERLAY`) can play short
audio cues at four moments. The audio is the operator's (a pack on the server's disk), so
it can be personal — a cloned voice, say — and is never part of the repository.

### 41.1 The pack

`EARCONS_DIR` (unset = feature off) is a directory with audio files (`.mp3`, `.ogg`,
`.opus`, `.wav`, `.m4a`, `.aac`; ≤ 2 MB each) and a manifest `earcons.json`:

```json
{"name": "My cues",
 "events": {"greet": ["hello_1.mp3", "hello_2.mp3"], "ack": ["ok.mp3"],
            "done": ["done.mp3"], "error": ["oops.mp3"]}}
```

| Event | When the pill plays it |
|---|---|
| `greet` | The pill opened (dropped if the user starts talking first, or after 2.5 s). |
| `ack` | A request was sent and nothing of the answer has arrived yet (once per turn). |
| `done` | A device action succeeded, or an answer was complete without being spoken (text mode). A spoken answer is its own "done". |
| `error` | The turn ended with an error or the session entered `ERROR` (once per turn). |

Several files per event: the phone picks one at random, never the same twice in a row.

**Time of day** (2026-10-13, follow-up): an entry can be an object instead of a name,
`{"file": "greet_buongiorno.mp3", "when": ["morning"]}` (`when` also as a single string).
Parts of the day, on the phone's local hour: `morning` 05:00–13:59, `afternoon` 14:00–17:59,
`evening` 18:00–22:59, `night` 23:00–04:59. A tagged file is a candidate only in its parts;
untagged files always are; unknown values are dropped (none left = untagged). If no file of
the event fits the hour, that cue stays silent (the «Ascolta» preview then plays any file).
The server passes `when` through in the view (`[{"file", "size", "sha256", "when"?}]`);
plain-name manifests and older phones (which ignore `when`) behave as before. An older
*server* skips object entries (logged), so tag the manifest only once the server is updated.
Unknown events, names that are not plain basenames (`^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`),
missing and oversized files are dropped and logged; a pack with nothing playable is "not
available". `brain-assist/scripts/earcons_manifest.py` writes the manifest from the file
names (`greet_*`, `ack_*`, `done_*`, `err_*`), keeping the `when` tags and `text`s of the
manifest it replaces; `--texts sheet.tsv` (header with `file` and `text` columns) fills the
texts.

**What a cue says** (2026-10-14): an object entry can carry `"text": "Bentornato, signore."`.
It never reaches the phone (not in the view, not in `version`); the server uses it to clean
voice transcripts (§41.5).

**Building and shipping a pack** (any language, your own voice): `docs/operate/voices.md` and
`scripts/voice/make_cue_pack.py` (renders the phrases through the speech endpoint, keeps the best take, trims,
normalises, writes this manifest with the `text`s). The design is one pack per installation, with no language
field; the smallest follow-ups are listed in §6 of that guide.

### 41.2 Who gets it

- `EARCONS_USERS` (CSV of user ids; empty = the installation's owner, `authz.owners`): only
  they see the pack and download its files. Everyone else gets `available: false` and 404s.
  A service token (`all`) is never a person.
- Each of them turns the cues on for themselves: `enabled`, default **off**, stored in
  `EARCONS_PREFS_STORE` (default `/data/earcons_prefs.json`).

### 41.3 Endpoints (bearer of the person)

- `GET /v1/app/earcons` → `{"available": bool, "enabled": bool, "pack": null |
  {"name", "version", "events": {"greet": [{"file", "size", "sha256"}], …}}}`.
  `ETag` over the whole view (flag included) and `Cache-Control: private, no-cache`;
  `If-None-Match` → `304`.
- `PUT /v1/app/earcons/prefs {"enabled": bool}` → the same view. Turning on without an
  available pack → `404 earcons.unavailable`.
- `GET /v1/app/earcons/files/{name}` → the audio bytes, only for a name listed in the
  manifest (never a path). `ETag: "<sha256>"`, `Cache-Control: private, max-age=86400`,
  `If-None-Match` → `304`; anything else → `404 earcons.not_found`.

### 41.4 Android

- **Cache** (`EarconStore`): the view and its ETag in SharedPreferences, the files in
  `filesDir/earcons/<profile>/`, each checked against the manifest's sha256. The pill only
  reads the cache; a sync runs from the settings card and, at most every 6 h (24 h while no
  pack is available), in the background when the pill opens. A pack no longer offered is
  deleted from the phone.
- **Playback** (`EarconPlayer`): a cue is ERI's voice, so it plays exactly like ERI's
  voice. While the pill's microphone is open the phone is in communication mode and ERI's
  answers are `USAGE_VOICE_COMMUNICATION` (`TrackPlayback`): the cue uses the same usage,
  so it comes out of the same device and the phone's echo canceller (whose reference is
  that stream) keeps it out of the microphone. Otherwise (the preview in Profili, a cue
  after the microphone closed) `USAGE_ASSISTANT`. Transient audio focus with ducking,
  volume 0.35 by default (Profili, per phone). *Since 2026-11-08 the volume and «mute in DND» are the person's, on the server (§182).*
  **Silent mode and Do Not Disturb** (changed 2026-10-13 after a test on a phone
  kept on silent, where the earlier `USAGE_ASSISTANCE_SONIFICATION` cues and even
  the preview were muted while ERI's answers played): the app no longer checks the ringer
  or DND. Neither stream follows the ringer, so the cues play whenever ERI's voice does;
  under DND the system applies its own rules for those usages to the cues and to ERI's
  voice alike. The preview always plays (an explicit tap), at the media volume.
  *Superseded for DND on 2026-10-14, see §41.6: the cues are silenced under DND again.*
- **When** (`EarconPolicy`, `core:assist`, pure and unit-tested): never while the user talks
  (`HEARING`) or ERI speaks (`SPEAKING`); a cue that has to wait expires after 4 s; a cue
  playing stops as soon as either starts. `greet` waits while the session is `CONNECTING`
  (it plays once the microphone, and so the echo canceller, is on).
- **Microphone**: the microphone is never ignored while a cue plays (2026-10-13: the first
  version did, and a sentence started over the greeting reached the server as 576 ms of
  audio), but **the cue's audio never reaches the server** (on a real phone the echo
  canceller can leave the greeting in the microphone, the held pre-roll carries it, and
  Whisper writes the greeting in front of the user's words; a turn spoken just after
  «Fatto, signore.» can come out garbled). While a cue plays, `AssistVoiceSession.cuePlaying(ms)`
  (the driver adds 250 ms of room echo to the cue's length):
  - the cue's echo does not open a turn; a voice clearly louder than it does, through the
    same echo gate as a barge-in over ERI (`BargeInGate`: echo measured in the first
    384 ms, then 560 ms of voice above it), and the turn opening (`HEARING`) stops the cue;
  - the pre-roll grows (up to 6 s) instead of sliding, until the cue is over and no voice
    was heard for `endSilenceMs`;
  - when the turn opens, the audio sent starts: at the first frame of the voice heard
    clearly over the cue (the barge-in gate's run, or a run of `bargeInSpeechMs` above
    the echo that the cue's end interrupted); otherwise at the first voice frame
    **after** the cue minus the normal pre-roll, and never before the cue's last frame,
    held pre-roll or not. A voice only as loud as the cue's echo cannot be told from it:
    what was said over the cue is dropped, what follows is sent;
  - the frames stay out of the noise estimate. A turn already streaming is never affected.
  The `ack` cue plays in `THINKING`, after the end of the user's sentence; talking over it
  is a barge-in like talking over ERI (same gate), sent from the barge-in's first frame.
- **Pill**: `VoiceController` builds the driver only for `AssistMode.OVERLAY` and only when
  the active profile has the cues on and on disk; otherwise nothing changes. The in-app
  voice chat never plays cues. `BrainAssistSession` is untouched.
- **Settings**: Profili → «Segnali vocali dell'assistente», shown only when the server
  offers a pack to the profile: on/off (server), volume (phone), «Ascolta» preview per event.

### 41.5 The cue heard as the user (server, 2026-10-14)

Belt and braces for what the phone lets through (an older app, an echo the VAD did not
see). For a person who may use the pack and has it on (§41.2: nobody else's phone plays
cues), every voice-turn transcript (`audio_end` on `/v1/assist/ws`) goes through
`earcons.strip_cue_echo` → `stt_filter.strip_cue_echo` with the manifest's `text`s:

- the whole cue at the START or the END of the transcript, exactly or almost (normalised
  words, `difflib` ratio ≥ 0.8; a cue of 3+ words may miss its first word); never one word
  more (that is the user's);
- only the END of a cue at the start, or only its BEGINNING at the end, word for word and at
  least 6 letters: the cue overlapping the turn's edge. Measured 2026-10-14 on whisper-gpu
  (large-v3-turbo): the last 350 ms of «Fatto, signore.» before «Che ore sono?» give
  «Signore, che ore sono?», and before a short word often «Signore.» alone;
- a cue shorter than 8 letters is never used; words in the middle are never touched; the
  whole transcript can go (then the turn is empty, as for noise). Each removal is logged
  (`brain-assist.earcons`: the cue and the lengths, never the rest of the sentence).

The dictation endpoint is not filtered (no cues play there).

**Whisper prompt** (same day): the auto-composed `STT_PROMPT` no longer appends the
household's names. Measured on whisper-gpu with several voices: with a name in the prompt
that sounds like a common short phrase (e.g. «Che ora»), that phrase was transcribed as the
name, and correctly without it; «Chiama <nome>.» is heard right either way. A name Whisper keeps getting wrong
can still go in `STT_VOCABULARY`.

**Voice turns in the model's prompt**: a voice turn's user message carries `[A voce:
trascrizione automatica, può contenere errori]` (per turn, so the cached system prompt stays
the same), and IDENTITY says: ERI is always ERI, never another person; a short, odd or
out-of-context voice message is a likely mistranscription — ask «Non ho capito bene: …?»
instead of guessing (2026-10-14: a mistranscribed «Che ore sono?» was answered «Sì, sono <nome>»).

### 41.6 Do Not Disturb silences the cues (Android, 2026-10-14, branch `fix/pill-feedback`)

Rationale: a cue playing with the phone in DND is unwelcome; the cues are a
courtesy, ERI's answers are not. Before each cue `EarconDriver` reads
`NotificationManager.currentInterruptionFilter` (no permission needed); priority only,
total silence or alarms only (2, 3, 4) count as DND (`EarconDnd`, `core:assist`, pure and
unit-tested; unknown counts as off). Under DND the cue is dropped (logged as `earcon <key>
silenced: Do Not Disturb`, never the file), and the session is not told a cue plays.
Setting in the earcons card: **«Silenzia i segnali in Non disturbare»**, per phone
(`EarconStore.muteInDnd`), **on by default**. ERI's spoken answers, the ringer/silent rules
of §41.4 and the preview are unchanged. Nothing changes on the server.

