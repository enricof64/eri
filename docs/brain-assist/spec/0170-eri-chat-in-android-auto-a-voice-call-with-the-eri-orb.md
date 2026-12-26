## 170. ERI Chat in Android Auto: a voice call with the ERI orb (2026-11-06, branch `feat/auto-orb-voice`)

**Why.** In the car the owner had to dictate to the Google assistant, which then sent a message to ERI. ERI Chat already has a real spoken conversation (voice mode, §161); this brings it to the car screen: open ERI Chat in Android Auto, tap «Parla con ERI», talk. App only, no server change: the call is the voice mode's own WebSocket turn-taking.

### 170.1 What the car shows

- **Template**: one `PaneTemplate` (standard, category IOT like ERI Brain's P6 app — owner's choice «orb semplice»: no navigation category, no custom surface, so Google Maps keeps guiding beside it). The ERI orb v2 is the pane image (`Pane.setImage`, 480 dp box), one pre-rendered PNG per state (`app-chat/src/main/res/drawable-nodpi/car_orb_{idle,listening,thinking,speaking,error}.png`, ~40–120 KB, drawn by `app-chat/tools/render_car_orbs.py` with `OrbPainter`'s recipe frozen at one frame: halo, rings, voice ripples, lilac/aqua comets, conic amber→lilac→aqua core, plasma, specular; rose for errors). Resources, not runtime bitmaps: nothing large crosses the binder at every state change.
- **Refresh budget**: a `PaneTemplate` is a free refresh while its title, number of rows and row titles do not change. The two rows keep fixed titles — «ERI» (status line: «Tocca «Parla con ERI» e parla», «Mi collego…», «Ti ascolto…», «Ci penso…» or the server's tool status, «ERI sta parlando», «In pausa · tocca «Parla con ERI»», «Non raggiungibile: …») and «Ultimo scambio» («Tu: … · ERI: …», shortened; Android Auto trims text further while driving) — so state changes never consume the host's five steps. Refreshes are conflated to ≤ ~3/s.
- **Actions**: primary «Parla con ERI» (start the call; then: listening → pause, thinking/speaking → interrupt and listen again, idle → listen) and «Fine». The image itself cannot be tapped (Car App images are not clickable).
- Orb mapping (`CarCall.orb`, pure): no call → idle; starting/connecting/thinking/confirming → thinking; listening/hearing → listening; speaking → speaking; error or failed start → error.

### 170.2 Voice

- `ChatCarCall` (app-chat `car/`): creates a new chat (`POST /v1/history/conversations`, server-titled) and opens one `AssistVoiceSession` with `client: chat`, `conversation_id`, `mode: car` (+ `context.mode = car`), `tts: true` — the call is in ERI Chat's history afterwards, like a phone voice chat.
- Microphone: the car's (`CarAudioRecord`, car API ≥ 5, `minCarApiLevel = 5`); RECORD_AUDIO is asked with `CarContext.requestPermissions` (Android Auto shows «continue on the phone»). The read loop is the pure `carPcmFrames` over a `PcmRecorder` (tested with a fake: frames, always stopped, host close = `CarMicClosed`).
- ERI's voice: `TrackPlayback(usage = USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)` with the car focus policy of P6 (exclusive transient while the mic is open, ducking while she only speaks, released when idle).
- **Turn-based** (`CarCall.VOICE`: `bargeIn = false`, continuous, waits 10 s / 9 s / 14 s after a question): the head unit's echo cancellation is not guaranteed for the guidance channel, so ERI's own voice must not cut her off. She speaks, then listens again by herself; a tap interrupts. The §161 endpoint logic (`audio_pause`, complete/incomplete silence) is unchanged.
- **End**: «Fine», the car disconnecting, or a goodbye that is ALL the user said (`CarCall.isGoodbye`: «basta», «basta così», «ciao ERI», «fine», «chiudi la chiamata», «abbiamo finito», fr/en equivalents, with courtesy words; «basta con le notizie, dimmi il meteo» or «ciao, che tempo fa?» do not end it).
- `CarMicCapture`, `CarAudioFocus`, `CarVoiceConfirmer` moved from `androidApp` to `core/assist` androidMain (`io.github.enricof64.eri.assist.car`), shared by both apps; ERI Brain's behaviour is unchanged.

### 170.3 Approvals during the call

An `approval_requested` (§26) during the call is decided by voice only for a short list of read-only kinds (`graph_refresh`): the car pushes a `MessageTemplate` «Conferma» (Approva / Nega, «Indietro» = Nega), the question is spoken by the system TTS («<title>. Approvi?») and a spoken «sì»/«no» answers it with the P6 rules (`VoiceConfirmation`: when in doubt nothing runs, two tries, then the buttons). The decision goes to `POST /v1/app/approvals/{id}` with the card's nonce; 45 s without an answer = denied.

Every other kind (ops, credential, finance, mail, MCP, browser, code...) is decided on the phone. A voice in a car cannot be told from a passenger or the radio, and the server cannot tell such a decision from a biometric one. So:

- Server: a connection that declared `mode: car` gets the card with `can_approve: false` and **no nonce** for those kinds (`viewer_can_approve(row, p, car=True)`; the list is `CAR_VOICE_KINDS`). The request then goes to the phone as a push, as if nobody who can approve was looking.
- App: `CarCall.spokenApprovalAllowed(kind, canApprove, nonce)` is false for those kinds: the car shows and says «Approvazione da dare sul telefono» and never listens for a yes.

### 170.4 Limits

- Android Auto lists Car App Library apps only when installed by Google Play: the sideload route is the P6 one (Obtainium + Shizuku, «set Google Play as install source» for ERI Chat), README «ERI in auto».
- The steering-wheel voice key and «Hey Google» stay with Google's assistant (no third-party replacement in Android Auto).
- No animation (templates are static images); while driving the host may hide or trim the row texts.
- The spoken approval uses the phone's system recogniser, which may listen through the phone's microphone rather than the car's.

**Tests.** `core/assist` `CarCallTest`: orb mapping for every phase and a whole turn's sequence, Italian status lines, last exchange (live and from history, shortened), goodbye phrases (positive and negative), turn-based config (no barge-in, continuous), tap per stage, the car microphone loop with a fake recorder (frames across chunk sizes, stop on cancel, host close).

