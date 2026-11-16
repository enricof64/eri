## 224. Voice turns: measured timeline, shadow counters, warm calendar, shorter cue (2026-11-15, branch `feat/voice-instrumentation`)

The cheap, measure-first part of `docs/design/2026-11-15-voice-speculation-and-fillers.md`: speculation on partial transcripts is NOT built; this section adds the numbers that decide it, a warm calendar read cache and a shorter acknowledgement cue.

### 224.1 The recorded timeline (`meta.voice`)

For every voice turn (an `audio_end` with a transcript) the stored assistant message gets `meta.voice` (internal, `public_message` never returns it), written after `done` with `history.update_message_meta`. Numbers only (plus tool names): no audio, no transcript, nothing the history does not already keep. Marks are offsets in ms from `audio_end` (the server's `t0`) and are monotonic; a mark that would go backwards is dropped, never invented. Missing fields are left out.

| field | meaning |
|---|---|
| `vad_tail_ms` | silence at the end of the received audio: what the phone's VAD waited before `audio_end` (null when there was no voice) |
| `stt_ms`, `stt_early_lead_ms`, `endpoint_hint` | transcription wait after `audio_end`; head start of the early transcript (§161.1); the `endpoint` hint the server sent (1 complete, 0 unfinished) |
| `route_ms`, `prefetch_ms`, `prefetch_tools {tool: ms}` | router, the prefetch phase, and each prefetched tool |
| `llm_first_token_ms` | first token of the first model step |
| marks `stt_end_ms` (a true offset from `audio_end`, so it includes waiting for a partial still in flight) ≤ `first_delta_ms` ≤ `first_piece_ms` ≤ `first_audio_ms` ≤ `total_ms` | STT done, first model text, first piece handed to the TTS, first audio byte sent, whole turn |
| `client_first_audio_ms` | the PHONE's own number (its clock, never part of the marks), see 224.2 |
| `shadow` | the per-turn shadow result of 224.3 |

`meta.trace.phases` (the «Non va» trace, §152) also keeps the phases a turn already measured: `stt`, `stt_early`, `route`, `prefetch`, `llm_first_token`. `VOICE_METRICS=0` turns the recording off.

### 224.2 WebSocket: optional `first_audio` (client → server)

`{"type":"first_audio","turn_id":"…","speech_end_to_first_sample_ms":1750}` — the phone measures, with its own clock, from the end of the user's speech (VAD close) to the first sample of this turn's answer written to the audio output. Announced in `ready.features` as `first_audio`; additive and optional: an old client never sends it, an old server answers `ws.unknown_type` (so a client sends it only when the feature is listed). Nothing is sent back; an unknown turn, a negative or non-numeric value is ignored silently. It may arrive before `done` (kept for the record) or after (the stored answer is patched).

**What the apps must send (optional follow-up, Kotlin/Swift not edited here):** Android (`AssistVoiceSession`/`TrackPlayback`) and iOS: on the first PCM write of an answer, if `features` lists `first_audio`, send one `first_audio` with `now - vadCloseTime`, where `vadCloseTime` is when the local VAD declared the end of speech (the same instant it sends `audio_end`). Once per turn.

### 224.3 Shadow counters on partial transcripts

When a voice socket asks for partials (`hello.partials`, §91), `router.route` is run on each partial and compared with the route of the final transcript. Only counts are kept (the last two partials' route keys and word lists live in memory until the final): `partials`, `route_equal` (last partial's groups + prefetch calls equal the final's), `route_equal_stable` (the last two partials agreed and equal the final's), `with_prefetch` / `with_prefetch_route_equal` (the same, only for finals that prefetch something), `stable_words` and `stable_prefix_equal` (the common word prefix of the last two partials is a prefix of the final), `lead_ms` (how long before `audio_end` the trailing run of partials agreeing with the final route began) and, per prefetched tool of the final route (`tools`), `tool_equal` (the last partial prefetched the same tool), `args_equal` (same tool and args) and its own `lead_ms`: the inputs of the design's decision rule (§3.8). Per-turn values carry tool names only, never args or text. Nothing is launched and nothing changes. Per turn in `meta.voice.shadow`; aggregated in memory in `GET /health/deep` under `voice.shadow_partials` (it never changes `status`). `VOICE_SHADOW_PARTIALS=0` turns it off. The comparison runs after `done` (off the critical path) and counts answered voice turns, not cancelled or empty ones. Not verified: a surface that does not request partials shows zeros.

### 224.4 Warm calendar cache (`VOICE_WARM_CALENDAR`, default off)

For a personal-scope principal only (not a work space), `calendar_list` (default window) and `agenda_brief` are started in the background when a voice WebSocket opens (`tts` or `partials` on) and again at `audio_start` if the entry expired; the prefetch of the first turn reuses them. Cached are the whole results of the same `_exec_tool` the prefetch runs, only when they succeeded. Key: user, person, space id, tool, canonical args, today's date: never shared between people or spaces. TTL `VOICE_WARM_TTL_S` (45 s) after completion; an in-flight warm is awaited for at most 3 s, then the real call is made; a failure of the calendar service is never cached and the call runs exactly as before. Any calendar write (`brain.calendar_create/update/delete`) or task write (service, routes, internal API) forgets everything (the calendar is shared in a family). Counters in `/health/deep` under `voice.warm_calendar`. Staleness bound: ≤ TTL for changes made outside brain-assist.

### 224.5 Shorter «one moment» cue (`VOICE_ACK_HINT`, default off)

The cue is the phone's (§41, §161.4: its own earcon pack, on a `status` or after `ackAfterMs`, default 1.5 s). With `VOICE_ACK_HINT=1` the server sends one `ack_hint {turn_id, after_ms, tool}` per voice turn (never repeated in a turn; not on a resume) right after the final transcript, only when the router predicts a slow tool that is really offered: `calendar_list` (not a write), `camera_look`, `web_search` (a narrower pattern than the router's `web` group), `set_timer`. `after_ms` defaults to 1200 (`VOICE_ACK_AFTER_MS`, 300–5000), overridable per surface: `VOICE_ACK_AFTER_MS_ASSIST` (pill), `_CHAT`, `_CAR`. Turns the router does not expect to be slow get nothing. The Android decoder maps unknown server types to `ServerMessage.Unknown` (verified); the iOS decoder was not checked. Truthfulness limit: the check knows the pill profile's closed tool set but not a work space's or an agent's allow-list, so in those a hint may name a tool the turn is not offered (the flag is off by default). **App follow-up (not done here):** when `ack_hint` arrives for the turn, lower that turn's `ackAfterMs` to `after_ms` (never above the default), keep the orb in THINKING while the cue plays, fade the cue when the real answer's first audio arrives, play it at most once. Pre-rendered spoken fillers are out of scope.

### 224.6 Tests and not verified

`tests/test_voice_instrumentation.py`: recorder (monotonic, missing fields, no content), shadow counters, warm cache (TTL, write invalidation, person and space isolation, failure fallback, in-flight await, end to end through the socket), cue gating and defaults, `first_audio` with old and new clients. Not verified: the iOS handling of unknown messages; any of it against the real stack or real devices; `client_first_audio_ms` stays empty until the apps send it; the decision rule of the design (§3.8) needs two weeks of `meta.voice.shadow` data.

