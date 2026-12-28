## 1004. Low-data voice profile (Opus over the assistant WebSocket) (2026-12-28, branch `assistant-contact-call-lowdata`)

The voice WebSocket (`/v1/assist/ws`, §1.3) sends raw PCM both ways. That is fine on Wi-Fi and wasteful on a weak 4G link
(or a roaming one). This adds a second audio **profile**, negotiated in `hello`, that carries the same voice as Opus
packets. Nothing changes for a client that does not ask.

### 1004.1 What was there (read from `assist/voice/ws.py` and the clients, not assumed)

| | Format | Rate | Payload |
|---|---|---|---|
| Up (phone to server) | PCM16 little-endian mono | 16 kHz, frames of 512 samples (32 ms) while the person speaks | 256 kbit/s, 1.92 MB per minute of speech |
| Down (server to phone) | PCM16 mono, between `audio_start {sample_rate}` and `audio_end` | 24 kHz, chunks as the TTS produces them | 384 kbit/s, 2.88 MB per minute of speech |

Opus was not supported (`hello.audio_format` other than `pcm16_16k` was a 400 `ws.audio_format`). There is no DTX or silence
suppression on the wire: silence inside an utterance is sent as PCM; between utterances nothing flows (the client sends
`audio_start`/`audio_end` around speech, its VAD decides). Jitter: the WebSocket is TCP, so there is no loss and no
reordering, only delay; the phone keeps a playout reserve (§211: 450 ms start, 300 ms refill) and a stall shows as an
underrun, never as a missing packet. Packet-loss concealment and FEC would do nothing here.

### 1004.2 Contract

* `hello.profile`: `"low"` asks for the low-data profile. Absent, `"standard"` or unknown: standard. **Keep sending
  `audio_format: "pcm16_16k"`** (or omit it): the profile is its own field so an older server, which rejects any other
  `audio_format`, still accepts the hello and ignores `profile`.
* `ready.audio`: `{profile, up, down, available}` always present on this server. `profile` is what is in force; `up` and
  `down` carry `codec`, `rate`, `channels` and, for Opus, `bitrate`, `frame_ms`, `dtx`. `available` lists what the server
  can do. **The client switches codec only after reading `ready.audio.profile == "low"`**; an old server sends no `audio` and
  the client stays on PCM. (`ready.profile` is the person's profile object and is unchanged.)
* `ready.features` gains `low_data` when the server can do it (libopus present in the PyAV build and `VOICE_LOW_DATA` not
  `0`). Not listed = the server answers `standard` whatever was asked: graceful fallback, never an error.
* **Packets.** Raw Opus (RFC 6716) packets, **one packet per binary WebSocket message**, no container, no length prefix: the
  message boundary is the packet boundary. Mono, voip application, VBR.
  * Up: 16 kHz, 16 kbit/s target, 60 ms frames. The phone may send **only the frames of speech plus about 200 ms of hang-over**
    (client-side DTX: the server decodes what arrives and concatenates, so omitted silent frames shorten the pauses and cost
    nothing). `audio_start` / `audio_pause` / `audio_resume` / `audio_end` are unchanged.
  * Down: `audio_start` carries `codec: "opus"`, `sample_rate: 24000`, `bitrate`, `frame_ms: 40`; then packets; the
    encoder tail is flushed **before** `audio_end`. A new `audio_start` starts a fresh encoder state.
  * A packet that is not valid Opus is dropped and answered with `error {code: "audio.bad_packet"}`; the turn goes on.
    The 60 s cap (`MAX_AUDIO_BYTES`) still counts decoded PCM.
* The codecs belong to the connection, not to the turn (a turn can re-attach to another connection), and transcoding is at
  the `Conn` boundary, so STT, partials, early STT and the silence detector keep seeing PCM and are untouched.

### 1004.3 Measured (simulated, `brain-assist/scripts/voice_profile_bench.py`)

A synthetic conversation (voiced signal with moving pitch and noise; 2.75 s speech, 2.25 s pause, repeated, 60 s) through the
real encoders. Payload is the bytes of the messages; the last column adds the per-message overhead of a TLS WebSocket
(2 B header down / 6 B up, 22 B TLS record, 40 B IP+TCP; ACKs and retransmits not counted).

| Profile | Payload kbit/s | MB per minute | With WS+TLS+TCP kbit/s |
|---|---|---|---|
| standard up, PCM16 16 kHz | 256.0 | 1.92 | 273.0 |
| standard down, PCM16 24 kHz | 384.0 | 2.88 | 389.1 |
| **low up**, Opus 16 kHz, 16k, 60 ms (all frames) | **14.3** | 0.11 | 23.4 |
| **low up** + client DTX (speech + 200 ms) | **9.4** | 0.07 | 14.9 |
| **low down**, Opus 24 kHz, 16k, 40 ms | **13.5** | 0.10 | 26.4 |

That is about **18x less up and 28x less down** on the payload; the per-message overhead is why 60 ms / 40 ms frames
(not 20 ms) are used. Real speech is not a synthetic signal: VBR lands a little under the 16k target in pauses and near it in
fast speech. This is a model, not a field measurement on a weak 4G link.

### 1004.4 How the client should choose

* On Wi-Fi or an unmetered link: `standard` (no encoding cost, best fidelity, the path every release has run).
* On cellular, a metered or a roaming link, or when the last round trips are slow: ask `profile: "low"`. The choice is made at
  `hello`; switching mid-call means reconnecting (the app already resumes with `session_id`).
* A person-level override («Use less data on mobile») belongs in the app settings; this section only fixes the wire.
* On older servers `ready.audio` is absent: stay on PCM.

### 1004.5 Env

`VOICE_LOW_DATA` (default `1`): `0` makes the server answer `standard` to everybody and drop `low_data` from
`ready.features` (no deploy needed to switch the profile off). libopus comes with `av` (already a dependency for call
recordings); if the build lacks it the profile is simply not offered.

### 1004.6 Tests and what is verified

`tests/test_voice_lowdata.py`: encode/decode round trip both ways, the bitrate bound, garbage refused, the negotiation and the
fallback (unsupported server, switch off, unknown value), the downlink over the real WebSocket (codec on `audio_start`,
every message a decodable packet, tail before `audio_end`) and the uplink (Opus packets reach STT, one bad packet is
reported and survived). **Not verified:** a real phone on a real weak link (the Android client is built separately against
these names), the perceived quality of 16 kbit/s speech through the real TTS voice, and server-side DTX on the downlink
(libopus as wrapped by PyAV does not expose it, so the downlink is plain VBR).
