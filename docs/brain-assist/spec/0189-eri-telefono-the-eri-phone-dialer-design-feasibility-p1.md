## 189. ERI Telefono: the ERI phone dialer — design, feasibility, P1 prototype (2026-11-09, branch `feat/eri-dialer`)

Owner, 09/11: «Deve essere qualcosa di super figo!». A dialer in ERI's design language — the orb v2 as the centrepiece, keypad, recents, favourites, contacts with T9 — that knows what the Brain knows about who you call, calls each contact on the right channel (cellular, WhatsApp, WhatsApp Business), records calls, and offers ERI actions after a call. This section is the design for all phases; **P1 is implemented** in `apps/brain-android/app-phone`.

### 189.1 Where it lives: a new app, `:app-phone` «ERI Telefono»

Decision: a **separate app module**, not a section of ERI Brain. Reasons:

- **Blast radius.** A dialer that becomes the default (P2) is on the emergency path: a crash, an ANR or a bad release of a big app (ERI Brain carries the Assist, voice models, car, push, calls import) must not take calls down with it. A small APK with its own release cadence can be rolled back alone.
- **Roles and permissions are per package.** ROLE_DIALER, READ_CALL_LOG, CALL_PHONE, the InCallService binding and full-screen intents belong to the dialer; ERI Brain should not have to hold them (nor the user be asked for them) to keep its Assist.
- **It is the family's pattern.** ERI Chat, Note and Task are separate apps on the same core (`core:onboarding`, `core:designsystem`, `core:network`); profile sharing from ERI Brain (`ImportSharedProfile`), `/v1/app/settings` mirroring (`AppSettingsMirror`) and the CI catalogue (`.github/android-apps.json`) already work per app.
- **What ERI Brain keeps.** The caller card overlay, the Samsung-recordings folder import and the per-call screens stay in ERI Brain (P7): they work whatever dialer is in use, so nothing is lost while ERI Telefono is a secondary dialer. The dialer reads the same server data (`GET /v1/app/caller`) instead of moving that code; when P2 needs the card inside its own in-call screen, the composable moves to a shared module (`core:calls`), not before.
- **Shared code moved now:** `PhoneNumbers` (`matchKey`, `toE164`) from `core:assist` to `core:model` (same package), so the dialer gets the caller-index key without the Assist's ONNX runtime.

The phone part works with **no profile at all** (a dialer must never depend on the server). Connecting ERI (token, QR, or ERI Brain's profile) adds the Brain card, «Chiama con» sync, after-call actions and recording upload.

### 189.2 Design language

ERI Brain's design system v1 (`core:designsystem`): Geist type scale, monochrome surfaces (`bg`/`s1`/`s2`, `t1`–`t3`), accents only for the orb and data, glass nav bar. From Samsung One UI: big round keys, generous spacing, the content in the lower half (one-handed on the Fold's cover screen), soft transitions. ERI's own:

- **The orb is the keypad button** in the middle of the nav bar (`BrainNavBar`, `OrbStyle.Nav`), and the **call button is the orb** with a handset on it (`OrbMode.SPEAKING` when a number is typed).
- **In call, the orb is the centrepiece** (260 dp, `OrbStyle.VoiceMode`) and follows the voice that speaks: **lilac = them (`SPEAKING`), amber = you (`LISTENING`)**, `THINKING` while dialling, `IDLE` on hold.
- **Two live waveforms**, iPhone-style bars, newest on the right: theirs above the line (aqua→lilac), yours below (amber). A badge always says what drives them (§189.3).
- Contacts get initials on a tint derived from the name (data colour), missed calls are rose, WhatsApp channels carry a small aqua mark.

```
 Tastiera                         In chiamata (preview / live)        Contatto
┌──────────────────────────┐    ┌──────────────────────────┐    ┌──────────────────────────┐
│ Telefono                 │    │ [ANTEPRIMA · ONDE STIL.] │    │          (MR)            │
│  (MR) Ma·ri·o Rossi  ☏   │    │        Mario Rossi       │    │       Mario Rossi        │
│  (MR) Maria Rinaldi  ☏   │    │      +39 333 …   02:41   │    │         amico            │
│                          │    │                          │    │ [Chiama][WA Business][▶] │
│      06 11 22 33         │    │          ( ◉ )           │    │ CHIAMA CON               │
│  ◉ Mario · amico · 3/11  │    │      orb 260 dp,         │    │ [Rete|WhatsApp|Business| │
│   (1)   (2)   (3)        │    │   lilac=loro amber=tu    │    │  Chiedi]                 │
│         ABC   DEF        │    │ ▁▃▇▅▂ ▁▆▇▃  ← loro       │    │ +39 333 …     [Chiama]   │
│   (4)   (5)   (6)        │    │ ───────────────────────  │    │ ┌ Cosa sa ERI ──── ◉ ┐  │
│   (7)   (8)   (9)        │    │ ▂▅▃     ▃▆▂ ← tu         │    │ │ L'ultima volta …   │  │
│   (*)   (0)   (#)        │    │ (muto)(tastiera)(altop.) │    │ │ • task aperto      │  │
│  [WA]   (◉☏)   [⌫]       │    │ (attesa)(● reg)(aggiungi)│    │ └────────────────────┘  │
│ ☆ Pref ◷ Rec (◉) 👤 ✦ERI │    │          (⊗ rosso)       │    │ [Anteprima in chiamata]  │
└──────────────────────────┘    └──────────────────────────┘    └──────────────────────────┘
```

Screens (P1): **Tastiera** (T9 suggestions above the keys with the matched part highlighted, number auto-shrinking, the Brain's one-line card when the number is known, DTMF tones only if the system's «toni tastiera» is on, long-press 0 = `+`, long-press ⌫ = clear); **Recenti** (grouped per number and kind, Oggi / Ieri / date, filter «Perse», missed badge on the tab); **Contatti** (search by word prefix or digits, letter headers, channel mark); **Preferiti** (starred contacts as tiles: tap = call on the chosen channel, long press = contact); **ERI** (profile, preview, recording switch, limits said plainly, permissions); **contact sheet**; **in-call** (preview and live companion); **dopo la chiamata** sheet.

### 189.3 In-call animation: what Android allows

| Source of «voice level» | Normal app | Default dialer (P2) | Shell via Shizuku (§189.8) |
|---|---|---|---|
| Uplink/downlink audio of a cellular call (`AudioRecord` VOICE_UPLINK/DOWNLINK/CALL) | no — needs CAPTURE_AUDIO_OUTPUT (signature\|privileged) | **no** — the role does not grant it | **yes**: the `shell` user holds CAPTURE_AUDIO_OUTPUT |
| Microphone `AudioRecord` during a call | silenced by the concurrent-capture policy | silenced | (not needed) |
| `Visualizer` on the output mix | call audio does not pass through the app mixer (modem/DSP path): nothing to see | same | — |
| Call state (idle / ringing / off-hook) | yes, READ_PHONE_STATE | yes, plus active / hold / dialling / mute per `Call` (InCallService) | — |

So, honestly: **without Shizuku the waveforms are a stylised animation** driven by what is real — the call phase, hold and mute. `TalkMotion` (pure, deterministic, tested) plays turn-taking: segments of 1.4–4.4 s held by one side with syllable-like bursts, the other side only back-channelling; the European ringback cadence while dialling (1 s on, 4 s off); flat on hold; your side flat when muted. The badge reads «ANTEPRIMA · ONDE STILIZZATE» / «IN CHIAMATA · ONDE STILIZZATE». **With the experimental recorder on**, the two waveforms and the orb follow the **real two voices** (uplink = you, downlink = them, 16 Hz updates of the RMS over −60..0 dBFS) and the badge says «REGISTRAZIONE · VOCI VERE».

### 189.4 «Chiama con»: cellular, WhatsApp, WhatsApp Business, «Chiedi»

| Target | How | Feasible |
|---|---|---|
| Cellular | `TelecomManager.placeCall` (CALL_PHONE); without the permission `ACTION_DIAL` pre-filled | yes |
| WhatsApp (`com.whatsapp`) voice call | WhatsApp's own «voice call» data row of the contact (raw contact with account type = the package, mimetype `…voip.call`): `ACTION_VIEW` on `Data/<id>` with that mimetype, package pinned — what the system Contacts app does | yes, when WhatsApp has synced the contact (needs READ_CONTACTS) |
| WhatsApp Business (`com.whatsapp.w4b`) | the same, account type `com.whatsapp.w4b` (the mimetype is matched by suffix, not hard-coded) | yes, same condition |
| Fallback, any WhatsApp | `https://wa.me/<international digits>` with the package pinned: the chat opens, one tap on the handset | yes (no public «call this number» intent exists) |
| Samsung **Dual Messenger** copy (Android user 95) | an app cannot start an activity in another Android user (INTERACT_ACROSS_USERS is signature-only; CrossProfileApps only covers work profiles where the app is installed): **«Chiedi»** fires the wa.me intent with no package, and Samsung's chooser offers both WhatsApp copies | only through the chooser |

Plan (`DialPlan`, pure): emergency numbers (`TelephonyManager.isEmergencyNumber`) **always** go to the system dialer pre-filled, whatever the channel; a WhatsApp choice whose app is not installed **on this phone** falls back to cellular and says so; a number WhatsApp cannot address (no international form) falls back to cellular.

**Where the choice is stored: the server.** «Call Mario on Business» is the person's choice about a contact, not a property of the phone, so by §182.1 it lives in `/v1/app/settings` as **`phone_contact_channels`**: `{match_key: channel}`, key = the number's last 9 digits (`PhoneNumbers.matchKey`, the caller index's key, so «06 11…» and «+33 6 11…» are one entry), channel ∈ `cell` \| `whatsapp` \| `whatsapp_business` \| `whatsapp_ask`, ≤ 500 entries, strict validation (422), the map is replaced as a whole on PUT. A missing key = cellular. The phone keeps an offline copy (`ChannelStore`, an `AppSettingsBinding`) and resolves the choice against what is installed. Without a profile it stays on the phone. **Web:** not editable yet (next step: a «Chiama con» selector on the contact page of the dashboard, Contatti); until then the phone is the only editor, which §182.1 allows for a first version since the value is already on the server.

### 189.5 The Brain in the dialer (the caller card)

The contact sheet and the keypad (≥ 9 digits) ask `GET /v1/app/caller?number=` — the same API as ERI Brain's caller card (P7a) — for **that number only** (4 s timeout, once per number per session, nothing offline): relation, «l'ultima volta», birthday within 14 days, up to three open tasks, the latest note. The address book and the call log never leave the phone. During a real call, ERI Brain's own caller-card overlay keeps working as today (it listens to the call state, not to the dialer).

### 189.6 After the call

When a call placed from ERI Telefono ends (call state back to idle; for WhatsApp, or without READ_PHONE_STATE, when the app comes back to the front), the «Dopo la chiamata» sheet opens: a note, then **Ricorda** (`POST` memory, tags `telefonata`, `eri-telefono`), **Task** (first line of the note, or «Richiamare <nome>»), **Nota contatto** (Monica note on the contact the Brain matched). The **summary** of the call itself comes from the recording through the P7b pipeline (transcript, summary, commitments) — with ERI's recorder directly (§189.8), with Samsung's recorder through ERI Brain's folder import.

### 189.7 v2 (design only): video calls

The contact sheet already shows a disabled «Video» button so the layout is final.

- **Google Meet:** `https://meet.google.com/new` opens Meet and creates a room; the link is shared from Meet itself (no API needed, nothing to store).
- **Nextcloud Talk:** with the person's Nextcloud integration (the server already holds its credentials, §182 / connectors), `POST /v1/app/talk/rooms` on brain-assist → `POST <nextcloud>/ocs/v2.php/apps/spreed/api/v4/room` (`roomType=3` public, `roomName` = «Chiamata con <nome>»), answer = the room token → link `<nextcloud>/call/<token>`. The phone then opens `ACTION_SENDTO smsto:<number>` with the link pre-filled: **the person presses send** (that is the confirmation; no SEND_SMS permission), and opens the room in the Talk app or the browser. Old rooms are removed by a nightly job after 24 h.

### 189.8 Call recording

**Samsung's recorder** (One UI 7+, «registra automaticamente») belongs to the **Samsung Phone app**: it works only while Samsung Phone is the default dialer. As a secondary dialer (P1) ERI Telefono keeps it — calls placed from ERI go through Samsung's in-call screen and are recorded as today, then imported by ERI Brain (P7b). **Becoming the default dialer (P2) switches Samsung's recorder off.**

**ERI's own recorder (EXPERIMENTAL, P1, off by default).** The owner already records with ShizuCallRecorder (GPL-3.0) through Shizuku, which is also how Obtainium installs. The mechanism, re-implemented clean-room (ERI is MIT; the approach is the one scrcpy, Apache-2.0, documents for its audio capture — nothing is copied from ShizuCallRecorder):

1. **Shizuku** (`dev.rikka.shizuku:api` + `provider`, Apache-2.0) runs a **UserService** — `recording/CallRecorderService` — in its own process **as the `shell` user** (uid 2000; `root` if Shizuku was started with root). The service has a `(Context)` constructor (Shizuku API 13) and presents itself to the audio policy as `com.android.shell` (`AttributionSource` for its own uid), since AudioRecord checks the package against the uid.
2. As shell it holds **CAPTURE_AUDIO_OUTPUT**, which (Android 11+) both allows the call sources and bypasses «other captures are silenced during a call». It opens **VOICE_UPLINK + VOICE_DOWNLINK** (two `AudioRecord`s, 16 kHz mono each → stereo, left = you, right = them, **real two-party levels**); if the modem refuses two concurrent call inputs, **VOICE_CALL** alone (mixed, one level for both). Encoding: AAC-LC with MediaCodec, 32 kb/s per channel, written as **ADTS frames** (crash-safe since §189.23 G12; it was MP4 before, unplayable after a kill), into a file the app opens and passes as a `ParcelFileDescriptor` (AIDL `ICallRecorder` / `IRecorderListener`).
3. When the recording stops (button, or the call goes idle), the app **uploads it straight to the Brain** — `POST /v1/calls` (P7b, multipart, `direction`, `number`, `timestamp`, `duration_s`), file name `eri-telefono-<ms>-<number>.aac` (`.m4a` before §189.23) (the server deduplicates by name) — so transcription, summary, commitments and the caller card's «l'ultima volta» follow exactly as for the folder import. A failed upload keeps the file in `no_backup/recordings/` for a retry.
4. **Gate** (`RecorderGate`, tested): switch off → «spenta»; Shizuku not running → «avvialo»; Shizuku < 11 → «aggiornalo»; not allowed → button «Consenti in Shizuku» (`Shizuku.requestPermission`); ready. No ERI profile → the button stays off (the recording would have nowhere to go). The record button is never hidden: disabled with the reason.
5. **Where the button is.** P1: on the **live companion** screen — when a call placed from ERI goes off-hook, opening ERI Telefono shows the orb, the timer, the waves, **● Registra / Ferma**, «Schermata» (back to the system in-call screen via `TelecomManager.showInCallScreen`) and «Chiudi»; mute, speaker, hold and hang-up stay on the system screen. P2: in ERI's own in-call screen next to mute/speaker.
6. **Legal.** Recording a call may require the other party's consent (France art. 226-1 c.p., as noted by P7): the switch's text says so; P2 adds the same one-time legal note as ERI Brain's import before the first recording.

Limits said plainly: vendor behaviour varies (some modems give silence on UPLINK/DOWNLINK and only VOICE_CALL works; some only the downlink); Shizuku must be restarted after each reboot (wireless debugging); a future Android may move the bypass to BYPASS_CONCURRENT_RECORD_AUDIO_RESTRICTION; WhatsApp/VoIP calls are not covered (VOICE_COMMUNICATION capture as shell needs Android 14+ and is best effort — not in P1). Untested on the Fold at the time of writing: P1 is the experiment.

### 189.9 Becoming the default dialer (P2)

| Topic | What it takes | Note |
|---|---|---|
| Role | `RoleManager.createRequestRoleIntent(ROLE_DIALER)`; the app must handle `ACTION_DIAL` with and without `tel:` (already in the P1 manifest) and ship an `InCallService` with `METADATA_IN_CALL_SERVICE_UI` (permission BIND_INCALL_SERVICE) | the user can give the role back to Samsung Phone in Settings → App predefinite at any time |
| In-call UI | `InCallService` gets every `Call` (state, details, `Call.Callback`); ERI's in-call screen from the P1 preview becomes real | the preview's screens and `TalkMotion` stay |
| ConnectionService | **not needed**: calls stay on the carrier's `ConnectionService` (Telecom); ERI is only the UI | a self-managed ConnectionService is only for ERI's own VoIP (not planned) |
| Emergency calls | always placed by Telecom; for an emergency call Telecom takes over: it unbinds the default dialer and binds the system dialer («takeControl», read in AOSP Telecom, §189.23). For ordinary calls there is **no** fallback to the system dialer: a crashed InCallService is restarted and gets the calls again (hence G1). ERI also keeps routing `isEmergencyNumber` to the system dialer from the keypad | to test on the Fold with 112 in the emulator / test mode only |
| Dual SIM | `TelecomManager.getCallCapablePhoneAccounts` + `EXTRA_PHONE_ACCOUNT_HANDLE` in `placeCall`; per-contact default SIM next to «Chiama con»; the recents show the SIM | P1 lets the system ask / use its default SIM |
| Call waiting, hold, swap, merge | `Call.hold/unhold`, `Call.conference`, `Call.mergeConference`, `swapConference`; second incoming call as a banner over the active one | |
| DTMF | `Call.playDtmfTone/stopDtmfTone` from the in-call keypad | P1's in-call keypad is visual only |
| Audio routing | `InCallService.setMuted`, `setAudioRoute` (earpiece / speaker / wired), `requestBluetoothAudio` / `CallEndpoint` (Android 14+) | |
| Lock screen / incoming | high-priority notification with a full-screen intent (USE_FULL_SCREEN_INTENT: granted to the default dialer on Android 14+), `showWhenLocked` + `turnScreenOn` activity, answer/decline actions, ringtone and vibration per the system | |
| Missed calls | the default dialer posts the missed-call notification itself (`TelecomManager.ACTION_SHOW_MISSED_CALLS_NOTIFICATION`), with «Richiama» and «Messaggio» | |
| Android Auto / car | Android Auto binds its own car-mode InCallService: **the in-car call UI stays the system's** (Auto's); nothing to build for the car | ERI in the car stays ERI Chat (§179) |
| Samsung recorder | **lost** while ERI is the default (§189.8): the Shizuku recorder must be proven first | the main reason P2 waits |
| Call screening / spam | `CallScreeningService` (ROLE_CALL_SCREENING) could use the Brain («numero sconosciuto, ERI non lo conosce») — later | |

### 189.10 Phases

- **P1 — prototype, secondary dialer (this branch).** `:app-phone` with keypad + T9, recents, favourites, contacts, contact sheet, «Chiama con» per contact on the server (`phone_contact_channels`), the Brain card, calls through the system (Telecom / ACTION_CALL, emergency to the system dialer), WhatsApp / Business / «Chiedi», in-call **preview** (simulated) and **live companion** for calls placed from ERI, «dopo la chiamata», **experimental Shizuku recorder** with real levels and direct upload. No default role, no InCallService. In the CI catalogue as `eri-phone`, **`"release": false`**, not published until the owner approves.
- **P1.1** — the web selector for «Chiama con» (dashboard Contatti); per-contact SIM; the recorder's legal note; on-device test notes from the Fold (which capture mode the modem allows).
- **P2 — default dialer.** InCallService + the real in-call screen (mute, speaker, BT, hold, merge, DTMF, the record button), incoming full-screen UI and lock screen, missed-call notifications, `core:calls` with ERI Brain's caller card composable shared. Only once the Shizuku recorder has replaced Samsung's on the Fold.
- **P3 — video calls** (§189.7): Meet link, Nextcloud Talk room + SMS with confirmation.

### 189.11 Tests

- brain-assist `tests/test_app_settings.py`: `phone_contact_channels` round trip, replaced as a whole, per person, validation (bad key, bad channel, wrong type, > 500).
- Android `core:model` `AppSettingsPlanTest.phoneChannelsTravelAsOneMap`.
- Android `app-phone`: `T9Test` (accent folding, word prefix, across words, initials, digits inside numbers with the range, single digit, ordering, text search), `DialPlanTest` (emergency always to the system dialer, CALL_PHONE missing, WhatsApp voip row, chat fallback with international digits, not installed → cellular, «Chiedi», choices keyed by the last 9 digits), `InCallMotionTest` (range and determinism, mute, hold/end, ringback cadence, turn-taking, orb hysteresis, bar history, dBFS level incl. stereo split, recorder gate, capture modes), `RecentsTest` (grouping across number formats, day headers, durations, after-call texts, channel codec, upload names).

### 189.12 Round 2 (2026-11-09, branch `feat/eri-dialer-p2`): the owner's test on the Fold

The owner installed P1 and compared it with Samsung Phone. What changed:

- **No visible call button** while typing: the action row slid under the nav bar on the cover screen (fixed 78 dp keys + a 132 dp suggestions block did not fit). Now the keys **size themselves to the height** (52–78 dp) and the bottom row is always there, like Samsung's: **[video «presto»] [the orb as the call button] [⌫]**. The orb **grows** (0.82 → 1) when a number is typed. The nav bar is plain — **Preferiti · Recenti · Tastiera · Contatti** — and is never a call trigger; ERI's page (profile, roles, recording, preview) moved to the **orb at the top right** of every screen.
- **Typing was «super lento»**: every key press ran the T9 search on the main thread, and the search folded each character of each contact with `Normalizer` + a regex. Now `T9.index` is built once per address book (on `Default`), the key press only writes the query, and `collectLatest` runs the search off the main thread (cancelling the previous one); ASCII letters take a lookup table. `KeypadSpeedTest`: < 40 ms per key over 3,000 contacts on the CI runner, same results as the old search.
- **⌫** tap = one digit, long press = all (with a haptic). **Paste**: long press on the number → «Incolla» (only digits, `+`, `*`, `#` are kept: «Tel: +1 555-0100» works).
- **Recenti**: long press a row → Elimina / Aggiungi ai contatti / Dettagli; «Cancella tutto» in the header. `WRITE_CALL_LOG` is asked when first used. It is a **hard-restricted** permission: a sideloaded app gets it only as the default dialer (the role grants it), so if Android refuses, a dialog says so and offers the role or Samsung Phone.
- **«Aggiungi ai contatti»** on the keypad and for unknown numbers: `ACTION_INSERT_OR_EDIT` with the number pre-filled (new contact or add to an existing one).
- **SIM**: with 2+ call-capable `PhoneAccount`s, a chip on the keypad (the SIM's label, short: «FR», «Free M», else «SIM n»; tap cycles auto → SIM 1 → SIM 2) and a per-contact default in the contact sheet; the call goes out with `EXTRA_PHONE_ACCOUNT_HANDLE`. Per-call beats per-contact; a removed SIM is ignored. The per-contact SIM is **device-bound** (an account id means nothing on another phone, §182.1): it stays on the phone (`SimStore`), unlike «Chiama con».

### 189.13 The orb's four roles, and the ERI pill for calls

1. **The call button** (§189.12). Long press = the pill.
2. **The in-call centrepiece**: breathes with the voices — swells with yours (amber, `LISTENING`), changes colour with theirs (lilac, `SPEAKING`); stylised unless the Shizuku recorder gives the real levels. On an incoming probable-spam number it turns `ERROR` (rose).
3. **Long press, anywhere** (the top-right orb, the call button, the in-call orb, «Chiedi a ERI di questa persona» in a contact sheet) = **ERI's voice pill** — ERI Brain's, through its trampoline `assist.AssistLaunchActivity` (`START_ASSIST`, family signature permission), with `EXTRA_ASSIST_PROFILE = "phone"` and the number on screen as `EXTRA_ASSIST_NUMBER`. **Not done yet (next step, ERI Brain + server):** the `phone` profile itself. That is ERI Brain reading the extra into the session, and the orchestrator preloading a small `phone` pack for `surface=assist/phone` (§180.7). The pack holds `contact_info`, the call log and «call X on WhatsApp/SIM» phone tools, `remember`, `task_add` and `follow_up`, with a one-line prompt hint: «calls and contacts first, answer in one sentence». Until then the long press opens the normal pill, which can already «chiama mamma» through its phone tools.
4. **On an incoming call** (ERI's own screen, P2): under the name, what ERI knows — the caller card's line (relation, «l'ultima volta», an open task) or, for an unknown number, the online lookup («Probabile spam · <source>», the company, «nessuna segnalazione online»). In the hybrid (§189.14) the same comes from ERI Brain's caller-card overlay plus the screening notification.

### 189.14 Samsung's own screening vs ours: the recommendation (hybrid)

Researched on 09/11:

- **Bixby Text Call** («Chiamata con testo») is part of Samsung Phone's in-call UI: **no public intent, API or SDK**, nothing can trigger it or read its transcript from another app. It exists only while **Samsung Phone is the default dialer**. If ERI takes ROLE_DIALER it is gone, together with Samsung's automatic recording and the Smart Call (Hiya) caller ID shown in Samsung's screen.
- **ROLE_CALL_SCREENING** is a role of its own (Settings → App predefinite → «App ID chiamante e spam»). A third-party app can hold it while Samsung stays the default dialer. Its `CallScreeningService` gets every incoming number before it rings and may only allow, block, silence or hide the call — no audio, no UI beyond a notification. **To verify on the Fold:** on One UI the same slot may belong to Smart Call; giving it to ERI could turn off Hiya's spam identification.
- **A «bot answers for you» (Google Call Screen style)** needs TTS into the uplink and the downlink as text. Not reliably possible:
  - InCallService gets no call audio.
  - Shizuku can capture the downlink (§189.8), but playing into the uplink depends on the modem and vendor (VOICE_CALL playback / `MODE_IN_CALL` are not honoured on most devices).
  - CallScreeningService has no audio at all (`setShouldScreenCallViaAudioProcessing` is system-only).
  So ERI's call screening stays **design only (P3)**, blocked on uplink injection. What is built instead: the **online lookup** and **«Rifiuta con messaggio»** (P2: `Call.reject(true, text)` — the carrier's SMS).

| | (a) ERI default dialer | **(b) Hybrid — recommended** | (c) Both, P2 as opt-in |
|---|---|---|---|
| Incoming calls | ERI's screen | Samsung's (Text Call, Smart Call/Hiya, recorder) | the person's choice |
| Caller card on incoming | in ERI's screen | ERI Brain's overlay (as today) + ERI's screening notification | both |
| Spam lookup | ERI (§189.15) | ERI via ROLE_CALL_SCREENING (opt-in; check Hiya stays on) | both |
| Recording | Shizuku only (experimental) | Samsung's automatic + ERI import (P7b); Shizuku from the companion | — |
| Outgoing, T9, WhatsApp, SIM, after-call, orb pill | ERI | ERI (secondary dialer) | ERI |
| Risk | Samsung features lost; ERI on the emergency path | none new | (a) only for who opts in |

**Decision:** (b) is the default; (a) stays an explicit opt-in, «Rendi ERI Telefono il telefono predefinito», with the warning and the one-tap way back (c).

### 189.15 Online lookup of unknown numbers

`GET /v1/app/caller/lookup?number=` (brain-assist `assist/call_lookup.py`; under the caller-card prefix because `/v1/calls/{cid}` would swallow `/v1/calls/lookup`):

- **Opt-in:** the person's `phone_spam_lookup` (`/v1/app/settings`, bool, default false). Without it the endpoint answers 403 `caller.lookup_off`.
- **The person's own contacts are never searched:** the caller index answers `verdict: contact` and nothing leaves the server.
- **Only the number goes out**, in its usual forms (`+33…`, `06…`), to **ERI's own SearXNG** (the `web_search` engine). Closed services (Truecaller, Hiya, Google) have no API that allows this; tellows' partner API is paid and not used.
- **Verdict** (pure `classify`, tested): a heuristic over titles and snippets that name the number — spam-report sites (tellows, Should I Answer, chi-chiama…) and it/fr/en words («truffa», «démarchage», «scam»…). Values: `spam` (two mentions, or a report site plus a mention), `likely_spam`, `business` (a company page names it), `unknown`.
- **Cache:** 7 days per person, keyed by a hash of the number (`CALL_LOOKUP_STORE`).
- **It never blocks a call.**

**Phone:** ERI page → «Cerca i numeri sconosciuti» (synced switch, explains what is sent where). The verdict shows:
- on ERI's incoming/in-call screen (P2);
- as a notification from `EriScreeningService` (hybrid: ROLE_CALL_SCREENING, which always lets the call through first, then looks up within 6 s);
- in Recenti («Possibile spam», from a local cache of the last 300 verdicts).

### 189.16 P2 as built (opt-in default dialer)

- `incall/EriInCallService` (BIND_INCALL_SERVICE; `IN_CALL_SERVICE_UI = true`, `IN_CALL_SERVICE_RINGING = false`: **Telecom keeps playing the ringtone**, ERI can never make an incoming call silent).
- `CallsRegistry`: `Call` → `CallUi`, audio state, actions: answer, reject, reject with message, end, hold/unhold, mute, route earpiece/speaker/BT/wired, DTMF, merge (conference), swap.
- `CallModel` (pure, tested against the `android.telecom` constants): which call is on screen (call waiting = a banner over the active call), which buttons exist, the speaker button (toggle, or chooser when Bluetooth is there).
- `InCallActivity`: over the lock screen, turns the screen on, proximity wake lock at the ear. «Dopo la chiamata» when the last call ends.
- `CallNotifications`: incoming CallStyle with a full-screen intent, ongoing with «Termina», missed calls (Telecom's `ACTION_SHOW_MISSED_CALLS_NOTIFICATION` to the default dialer).
- **Emergency:**
  - `isEmergency` = the SIM's `isEmergencyNumber` **or** a built-in list (112, 911, 999, 15, 17, 18, 118…), so a telephony error never makes an emergency call ordinary.
  - As the default dialer, `placeCall` directly (ACTION_DIAL would come back to ERI), falling back to the system dialer.
  - The in-call screen never offers recording or «Aggiungi» on an emergency call.
  - for an emergency call Telecom unbinds ERI and binds the system dialer (§189.23 G17: ERI then closes quietly).
- **Role revoked:** checked at every resume; P1 (secondary dialer + live companion) comes back by itself.

**Untested on a device** (no Telecom in unit tests): the first try on the Fold must cover an incoming call, call waiting, Bluetooth in the car (Android Auto keeps its own UI), an emergency-number dry run (only the code path to Telecom — never a real call), role revocation and the way back to Samsung.

**Tests (round 2).**
- Android: `CallModelTest` (Telecom constants, primary/waiting/background, actions incl. emergency, speaker button, SIM picker, emergency list) and `KeypadSpeedTest` (search budget, same results, paste, emergency via Telecom as default, SIM carried, group ids for delete).
- brain-assist: `tests/test_call_lookup.py` (off by default, contacts never searched, spam verdict + cache, bad number, pure classifier) and `phone_spam_lookup` in `test_app_settings.py`.

### 189.17 Round 3 (2026-11-09, branch `feat/eri-dialer-r3`): layout, Recenti, three WhatsApps

- **Keypad:** the number is always at the top. Below it are the Brain's line and the chips. Below those is a compact, scrollable suggestions list (≤ 3 rows, «N contatti ▾» collapses it), then the keys. Before this, the suggestions pushed the number off-screen while typing.
- **Recenti:**
  - «Cancella tutto» asks for confirmation.
  - Swipe left on a row = iPhone-style delete: the red «Elimina» shows under the row, then a snackbar with «Annulla». The row is hidden at once and really deleted only when the snackbar goes away, since the call log has no undo of its own.
- **Three WhatsApps.** The owner has WhatsApp, a **Samsung Dual Messenger copy** (badge, Android user 95) and WhatsApp Business. The system chooser for wa.me links offers only the first and the last. New channel **`whatsapp_clone`** («WhatsApp 2»; server validation updated):
  - **Detection:** `LauncherApps.getProfiles()` and the `com.whatsapp` activities of the other profile — the API launchers use to show the badged icon.
  - **With Shizuku:** the shell service (the recorder's UserService) runs `am start --user <id> -a VIEW -d https://wa.me/<digits> -p com.whatsapp`. The shell may start activities in other users. The command is an argument list and `ShellChat` accepts only a wa.me link, only the two WhatsApp packages, only a user id in 1..999.
  - **Without Shizuku:** `LauncherApps.startMainActivity` opens the clone on its chat list. There is no public way to reach its chat directly.
  - **No clone on this phone:** the chooser, else the network.
  - **«Chiama con» options:** Rete · WhatsApp · WhatsApp 2 · Business · Chiedi. Calls inside the clone, as opposed to its chat, are not reachable: its contact rows live in user 95's contacts provider.

### 189.18 The in-app contact editor

«Aggiungi ai contatti» and «Modifica» no longer hand off to other apps (the chooser showed «App Manager / NovaDial / Rubrica»).

- **The editor:** name, numbers with labels (cellulare, casa, lavoro, altro), e-mails, company and notes. No photo yet: the Contacts app still sets it.
- **Writing:** directly to ContactsContract with `ContentProviderOperation`s. `ContactDiff` (pure, tested) computes the row-by-row inserts, updates and deletes against the loaded raw contact.
- **Account for a new contact:** picked when several exist. Offered are the accounts that already hold contacts **and** whose sync adapter uploads contacts (`ContentResolver.getSyncAdapterTypes()`: Google, DAVx⁵ for Nextcloud…). The phone's local account comes first. Read-only publishers (WhatsApp, Telegram…) are left out.
- **Raw contact to edit:** the first one that WhatsApp & co. did not write.
- **Delete:** with a confirmation saying it also goes from the synced account.
- **Permission:** WRITE_CONTACTS is asked on first save or delete.

### 189.19 The caller card in the call screens

A compact card under the name: relation, «l'ultima volta», birthday soon, number of open tasks. Tap to expand it to the last talk, up to three open tasks and the latest note. It is the same `/v1/app/caller` data as ERI Brain's overlay. Where it appears:
- the P1 live companion, for calls placed from ERI;
- the preview;
- the P2 in-call and incoming screens.

For an unknown number, the online lookup line (§189.15) takes its place.

**Keypad in a call:** it now replaces the orb, the waves and the controls with a sheet that sizes its keys to the space, plus «Nascondi». It used to slide under the waves and cut the 4–6 row.

**Tests (round 3).**
- Android `Round3Test`: clone plan and fallbacks, `ShellChat` refusals (injection, foreign host, other package, user 0), new-contact inserts, row-by-row edit diff, unchanged = no writes, writable accounts and labels.
- brain-assist `whatsapp_clone` in `test_app_settings.py`.

### 189.20 Default-dialer readiness (2026-11-09, branch `feat/eri-dialer-dd`)

Owner's decision, 09/11: ERI Telefono becomes his **default phone app**. Call screening (a bot answering for him) is dropped: no call forwarding, and Shizuku cannot inject audio into the uplink. The hybrid ROLE_CALL_SCREENING service of §189.14 is removed. Only the opt-in online lookup stays, shown on ERI's incoming screen and in Recenti. What was added to make P2 a daily driver:

- **Incoming «Rispondi» from the notification** opens the in-call screen with the call id (an activity PendingIntent). Android 12+ forbids starting an activity from a notification's broadcast receiver.
- **Missed calls:** the notification Telecom asks for gets **«Richiama»** (placed at once) and **«Messaggio»** (SMS app, number filled). Opening Recenti marks missed calls read and clears the system notification (`cancelMissedCallsNotification`, default dialer only).
- **Full-screen intent:** on Android 14+, if the person revoked it, the ERI page shows a card that opens the system setting. Without it, a call with the screen off would only be a notification.
- **A call waiting for its SIM** (`STATE_SELECT_PHONE_ACCOUNT`: «chiedi ogni volta», or a call started by another app or the car) shows «Con quale SIM?» and `phoneAccountSelected`. Without it such calls would hang.
- **Codes:**
  - `*#*#…#*#*` → `sendDialerSpecialCode`;
  - `*#06#` → the system's device info (apps cannot read the IMEI);
  - other MMI/USSD (`*21#`, `*#21#`, `##002#`, `*123#`) → placed through Telecom, so the telephony stack shows its own result;
  - never through WhatsApp or a contact's channel.
- **Voicemail:** long press on 1 → `voicemail:` through Telecom.
- **Blocking:** «Blocca numero / Sblocca» in Recenti and in the contact sheet, on the system's BlockedNumberContract (shared with Messages and Samsung). Only as the default dialer.
- **«Rifiuta con messaggio»:** up to 5 texts, editable on the ERI page. They are the person's choice, so they are synced (`phone_reply_templates` in `/v1/app/settings`, strict validation). Empty = the app's three.
- **Recording (still experimental, opt-in), §189.21.**

### 189.21 Recording as the default dialer

Samsung's recorder does not run while ERI is the default, so the Shizuku recorder must hold up:

- **Automatic recording:** off / all / unknown numbers / chosen contacts («Registra sempre» in the contact sheet). It is device-bound (Shizuku is this phone's), so the setting is local. **The «never record» list wins over every mode** (and over «Registra sempre»): the contacts the caller index flags `excluded` are kept on the phone (encrypted; refreshed whenever ERI Telefono loads its lists, once per app start) and the rule skips them BEFORE a recording starts, not only after the upload. The server keeps its own exclusion (nothing transcribed, audio deleted). Until the first index fetch the list is empty: the server side is then the only guard. A manual «Registra» press is still the person's own choice.
- **When it starts:** once per call, when the call first becomes active; never on an emergency call.
- **Indicator:** the ongoing-call notification says «● Registrazione in corso», and the screen shows the red dot and «VOCI VERE».
- **When it cannot start** (Shizuku off, not allowed, not connected, the modem refuses): a notification says «Questa chiamata non viene registrata» with the reason. A silent miss is the worst failure.
- **Upload:** straight to `/v1/calls`, with a retry on failure (§189.8).

### 189.22 Test checklist for the Fold (run before relying on it)

The owner runs this on the Galaxy Z Fold after «Rendi ERI Telefono il telefono predefinito». Mark each ✓/✗; any ✗ on emergency or incoming → «Torna a Samsung Telefono» and report.

**Incoming**
1. Screen off, phone locked → full-screen ERI incoming screen; answer, talk, hang up.
2. App killed (swipe it from recents), phone locked → same as 1.
3. Phone in use (another app open) → heads-up with Rispondi / Rifiuta; both work.
4. Rifiuta con messaggio → the SMS arrives (own templates from the ERI page too).
5. Ringtone and vibration follow the system's sound settings; with Non disturbare it stays silent (Telecom rings, not ERI).
6. Call waiting: a second call during a call → banner «In arrivo»; Rispondi holds the first; Scambia; end one, the other continues.
7. Missed call → notification with Richiama and Messaggio; opening Recenti clears it.

**Outgoing and in call**

8. Mute, Altoparlante, Bluetooth earbuds; in the car with Android Auto: the call goes through, audio in the car, Auto shows its own UI.
9. Attesa / riprendi, Aggiungi chiamata, Unisci (operator conference), Scambia.
10. DTMF: call a voice menu and press keys (the keypad sheet, «Nascondi»).
11. Proximity: the screen goes dark at the ear, back on when moved away.
12. Duration counts; hanging up from the screen and from the notification always ends the call.
13. Dual SIM: the chip on the keypad, the per-contact SIM; with «chiedi ogni volta» the in-call screen asks «Con quale SIM?».

**Special numbers**

14. Emergency: dial 112 only on an emergency-test number or with the SIM's test mode — **never a real emergency call for testing**. Check only that ERI hands it to Telecom without asking anything. On the lock screen the system's emergency dialer stays available.
15. Voicemail: long press on 1.
16. `*#06#` opens Info sul telefono; `*21#` / `*#21#` (forwarding status) shows the operator's answer.

**Recording (if Shizuku is on)**

17. Manual ● Registra; auto mode «Tutte»; with Shizuku stopped, the «non viene registrata» notification; the recording arrives in ERI (transcript, summary, card).

**Call log, contacts, blocking**

18. Recenti shows calls made with ERI and with other apps; swipe-delete and undo; Cancella tutto with confirmation.
19. New contact / edit / delete in the app (Google or Nextcloud account) and it syncs.
20. Blocca numero: calls from that number are rejected (and it shows in Samsung's block list).

**Fallback**

21. «Torna a Samsung Telefono» → Samsung answers the next call (Text Call and its recorder back).
22. Crash during a call: the debug simulator's «Arresto anomalo» button, or `adb shell am crash io.github.enricof64.eri.phone.debug`. The call must stay up: Telecom keeps it, restarts ERI and hands the call back (there is no fallback to the system dialer for ordinary calls). Twice within 10 minutes → the plain safe screen and the «Torna a Samsung» notification (§189.23 G1).

**Android Auto (ERI as the default phone app, §189.31)**

23. Connected to Android Auto, phone locked in a pocket: a call from the car's dialer, from the steering-wheel voice and from ERI Chat's car call goes out; the car shows Android Auto's own call screen; the audio is in the car.
24. An incoming call while projecting: the car rings and shows it; the phone shows NO ERI full-screen and NO heads-up (at most a quiet notification). Missed while driving → ERI's missed-call notification on the phone afterwards.
25. After a call in the car, nothing of ERI pops up on the phone (no «Dopo la chiamata»); unplugging the car mid-call brings the call back on ERI's screen.
26. With Shizuku on and «Registra tutte»: a call recorded on the phone and then carried into the car keeps recording and ends with the call. A call that starts while projecting is NOT auto-recorded (ERI is not bound, §189.31): check that this is what happens, nothing else.
27. ERI Chat in the car: «chiama Anna» uses Anna's channel and SIM from ERI Telefono; «chiama Anna su WhatsApp» starts a WhatsApp call with Shizuku on, and says why not without it (no silent cellular call).

**Tests (readiness).**
- Android `ReadinessTest`: codes vs numbers and their routing, never WhatsApp; emergency still first as default; auto-record rules incl. never emergency; reply templates.
- brain-assist `phone_reply_templates` in `test_app_settings.py`.

### 189.23 Gap list from the open-source dialers, reconciled (2026-11-09, branch `feat/eri-dialer-gaps`)

A separate study compared app-phone with AOSP Dialer and Telecom, LineageOS and GrapheneOS Dialer (Apache-2.0), and Fossify Phone, Koler and BCR (GPL-3.0, ideas only). It was read on 73b228c7, before p2.3 (report kept outside the repository). Reconciled against main bf9d6856, then closed here. Nothing was copied; the ideas cited are AOSP incallui (ProximitySensor, InCallPresenter, AudioRouteSelector), AOSP dialer (MissedCallNotifier, SpecialCharSequenceMgr) and the AOSP/GrapheneOS simulator.

**P0: both closed**
- **G1, cold-start crash path:**
  - the in-call path (InCallService, CallsRegistry, CallNotifications, InCallActivity) no longer needs the app container;
  - Application.onCreate builds the container inside try/catch and otherwise enters safe mode (the app shows a plain screen with «Torna a Samsung»);
  - `onCallAdded` runs each step on its own;
  - every crash while a call is live is counted (`commit()` before the process dies). Two within 10 minutes = crash loop: a plain in-call screen with only Telecom's controls, plus a «si è interrotto durante una chiamata · Torna a Samsung Telefono» notification. The debug simulator has a crash button to test it.
- **G2, SELECT_PHONE_ACCOUNT:** done in p2.3. It reads `Call.AVAILABLE_PHONE_ACCOUNTS` from the intent extras, as AOSP; «Termina» disconnects. The safe screen offers it too.

**P1: all closed**
- **G3, missed calls:**
  - the name comes from the call log, read with `goAsync`;
  - the delete intent is Telecom's `CLEAR_MISSED_CALLS_INTENT`, and «Richiama» uses Telecom's `CALL_BACK_INTENT` when given;
  - «Messaggio» is an activity PendingIntent;
  - marking read and cancelling on Recenti was already done in p2.3;
  - the ERI page warns when READ_PHONE_STATE is missing.
- **G4, full-screen intent:** without the full-screen permission or with notifications off, `onCallAdded` opens the screen directly; the ERI page has cards with deep links.
- **G5:** the call notification is the InCallService's **foreground** notification (type `phoneCall`; FOREGROUND_SERVICE_PHONE_CALL): CallStyle `forIncomingCall` / `forOngoingCall`, `stopForeground` before a new alert.
- **G6, conferences:** `parentId` keeps participants off the screen and out of waiting/held; «Conferenza · N persone» → Gestisci → Privata (`splitFromConference`) / Termina; `onParentChanged` / `onChildrenChanged`.
- **G7, Bluetooth:** BLUETOOTH_CONNECT (manifest + request); the chooser lists each device (`supportedBluetoothDevices` → `requestBluetoothAudio`); earpiece/headset are asked as `ROUTE_WIRED_OR_EARPIECE`; ERI never touches SCO or the audio mode. (`requestCallEndpointChange` on Android 14+ is left for later; the old API still works.)
- **G8, DTMF:** the tone plays on key-down and stops on key-up, at least 150 ms; only the 12 keys.
- **G9:** `onPostDialWait` → «Inviare i toni …?» → `postDialContinue`.
- **G10, call waiting:** «Rispondi e chiudi»; hold only with SUPPORT_HOLD **and** HOLD; Scambia replaces Attesa when a call is held.
- **G11:** `onBringToForeground(showDialpad)` → the screen (with the keypad).
- **G12, recorder:**
  - `stop` and `setPaused` are oneway and `start` runs off the main thread;
  - `linkToDeath` ends the recording when the shell process dies;
  - the file is ADTS AAC, fsynced about every 2 s;
  - reads use `READ_NON_BLOCKING`;
  - a SPLIT capture with one side digitally silent for 8 s falls back to VOICE_CALL;
  - a held call is not recorded;
  - only the conference parent is recorded;
  - a recording that ended with an error is still sent when it holds over 3 s.
- **G13:** FLAG_KEEP_SCREEN_ON on the call screen; no proximity screen-off while the keypad is open.

**P2: all closed**
- **G14:** done in p2.3.
- **G15:** «Gestisci i numeri bloccati» (`createManageBlockedNumbersIntent`); an emergency number is never blocked.
- **G16:** «Chiamata terminata» stays by cause: local 200 ms, remote/error 2 s, missed 0, else 5 s.
- **G17:** unbound with live calls (emergency takeover) → close quietly, the cut recording is dropped.
- **G18:** done in p2.3.
- **G19:** ERI never dismisses the keyguard. Recreating the activity for call waiting is not needed in Compose.

**P3**
- **G20:** the end button's description is localised. Announcements and custom actions are still open.
- **G21:** in car mode (`UI_MODE_TYPE_CAR`) ERI does not start the phone screen; Android Auto keeps its own.
- **G22:** the SIM shows in Recenti with two SIMs. «Ricorda la SIM» is still open.
- **G23:** optional vibrations: open.
- **G24:** SPEC drift fixed. §189.8 now says ADTS; §189.9 and §189.16 say no system-dialer fallback for ordinary calls and takeover for emergencies; checklist item 22 rewritten.
- **G25, debug call simulator** (`src/debug`, not in release builds): a CALL_PROVIDER `ConnectionService` whose calls go through Telecom to ERI's InCallService. It covers ringing, call waiting, outgoing with `;1234#` post-dial, hold, merge (Conference with separate/disconnect), remote hang-up, «con quale SIM?» (outgoing without an account) and a crash button. Android asks to enable the account once. **Not run in CI:** the self-hosted runner has no emulator system image. Making it an instrumentation suite needs an AVD on the runner, and that is a next step.

**Untested on a device.** Run the simulator first, then the §189.22 checklist.

### 189.24 The contact editor, full field set

The owner compared it with Samsung's editor. It now writes the standard ContactsContract rows Samsung writes, so DAVx⁵ carries them to Nextcloud and on to Monica:
- **Name:** prefix, first, middle, last, suffix, phonetic first and last, nickname.
- **Numbers:** with labels (cellulare, casa, lavoro, fax, altro).
- **E-mail:** with labels.
- **Informazioni lavoro:** company, department, job title.
- **Postal addresses:** street, postcode, city, region, country, type.
- **Date importanti:** birthday, anniversary, other.
- **Websites.**
- **Relazioni:** spouse, partner, child, mother, father, parent, brother, sister, friend, custom. Monica's relationships map onto these.
- **Groups** of the account.
- **Notes.**
- **Ringtone per contact:** `RawContacts.CUSTOM_RINGTONE`, from the system picker.
- **Photo:** gallery (photo picker) or camera, cropped to the centre square, 720 px JPEG, one Photo row (the vCard PHOTO). It replaces the old «per ora la foto dall'app Contatti» note.

How it behaves:
- **Short view:** name, numbers, e-mail and company. «Mostra di più» opens the rest, already open when the contact has something there.
- **Draft model:** generic rows keyed by `data1…data14` (`DataRow`). Only the known mimetypes are loaded, so **rows of any other mimetype are never touched** and editing round-trips them.
- **Diff:** updates only the columns the editor knows; tested.
- **Account for a new contact:** the last one used, else the first **DAVx⁵** address book, shown by its own name as Samsung does (e.g. «Contacts (<account>)»).

**Tests (round 4).**
- `GapsTest`: G1 crash loop, G6 children, G7 routes, G8 DTMF, G10 hold and swap, G12 ADTS header, G16 delays.
- `Round3Test`: generic-row diff, inserts without empty columns, draft helpers, DAVx⁵ default account and label.
- `CallModelTest`: route bits updated.

### 189.25 The owner's Fold, read through Shizuku (2026-11-09, branch `fix/eri-dialer-p25`)

The device: SM-F971B, **Android 17 (SDK 37)**, One UI 9.0. The reading was taken on 1.0.1423 (p2.3).

**Roles and settings found**
- **Default phone app:** still Samsung Phone. Telecom logs «Skipping binding to EriInCallService» (expected).
- **Call screening:** held by a third-party app (SpamBlocker). ERI does **not** ask for that role (§189.20 dropped it) and coexists.
- **Samsung's Smart Call / Hiya:** disabled.
- **Full-screen intent:** the appop is **deny** for ERI Telefono. The ERI page now shows the full-screen card **before and after** the switch, with the deep link to «Notifiche a schermo intero». Whether holding ROLE_DIALER grants it on SDK 37 is checked live (`canUseFullScreenIntent`), not assumed. Without it, `onCallAdded` opens the screen directly (§189.23 G4).
- **Manifest:** p2.3 lacked BLUETOOTH_CONNECT and the phoneCall foreground service; both came with p2.4. RECORD_AUDIO is not needed: the shell records. MANAGE_OWN_CALLS is only in the debug build, for the simulator. WRITE_CONTACTS is asked when the editor first saves or deletes.

**Fixed here**
- **The SIM of a call.** The log showed `requestedAcct: none` for calls placed by ERI. Now every call carries an explicit account, chosen in this order:
  1. the chip's or the contact's SIM, if it can call;
  2. otherwise the system's default outgoing SIM;
  3. otherwise the only usable one.

  Only when two SIMs work and none is the default does Telecom ask.
- **A SIM that cannot call** (IT: «Solo chiamate di emergenza» since 08/11):
  - its state comes from `TelephonyManager.createForPhoneAccountHandle(h).serviceState` (emergency only / no service / off), or from a disabled account;
  - it is shown greyed on the keypad with the reason («IT · solo emergenze»);
  - it is left out of the contact sheet's SIM choice;
  - the chip never lands on it and `resolve` never picks it;
  - an emergency number is unaffected: it goes to Telecom, which uses any SIM.
- **Shizuku** runs as shell, v13.6.0. The shell holds CAPTURE_AUDIO_OUTPUT and CAPTURE_VOICE_COMMUNICATION_OUTPUT, so the recorder route is viable. But Shizuku **stops when USB is plugged or unplugged, and at every reboot**:
  - the recorder is checked at the call's start (§189.21);
  - the «Questa chiamata non viene registrata» notification now opens Shizuku;
  - the recorder card explains starting it with «Debug wireless» (Android 11+, no computer) and the auto-start option where Shizuku offers it.
- **WhatsApp:** user 0 has `com.whatsapp` and `com.whatsapp.w4b`; user 95 (DUAL_APP) has `com.whatsapp`. This confirms §189.17.
- **Contacts:** the DAVx⁵ account `at.bitfire.davdroid.address_book` holds 628 contacts and is the default for new contacts (§189.24). Google ×3 and the SIM are offered as well. WhatsApp, Telegram and Signal are read-only sync adapters and are left out of «Salva in».

**Tests:** `SimStateTest` — an emergency-only SIM never picked even when chosen, the chip skips it, default and single SIM explicit, Telecom asks only when two usable SIMs have no default.

### 189.26 Recording: what ShizuCallRecorder teaches, and Wi-Fi calls (2026-11-09, branch `feat/eri-dialer-vowifi`)

**ShizuCallRecorder** (github.com/kitsumed/ShizuCallRecorder) works on the owner's Fold today. Its licence is **GPL-3.0** with Section 7 terms, so ERI (MIT) takes **ideas only, no code**. What its sources show:
- **Call detection without being the dialer.** It runs an InCallService that Telecom binds as **NON_UI**: since Android 12, Telecom also binds the non-UI InCallServices of apps holding the `MANAGE_ONGOING_CALLS` app-op, which the shell can grant. It gets real `Call` objects and states while Samsung Phone stays the default. To check the binding during a call: `adb shell telecom is-non-ui-in-call-service-bound <package>`. It tracks one call at a time. *For ERI:* a possible next step for secondary-dialer mode is to grant the app-op through Shizuku. ERI's own P1 companion would then get real call state and the record trigger without ROLE_DIALER. Not done here.
- **Capture in the shell process.** It runs through app_process with scrcpy-style workarounds: a fake ActivityThread and ApplicationInfo for `com.android.shell`. It creates AudioRecord by reflection and offers plans that combine sources: VOICE_CALL; UPLINK; DOWNLINK; UPLINK+DOWNLINK; VOICE_COMMUNICATION or VOICE_RECOGNITION + DOWNLINK; REMOTE_SUBMIX; AudioPlaybackCapture. CAPTURE_AUDIO_OUTPUT is what lets the shell bypass «other captures are silenced during a call»; Android 17 is moving that bypass to BYPASS_CONCURRENT_RECORD_AUDIO_RESTRICTION. VoIP needs VOICE_COMMUNICATION capture, which only the shell can do since Android 14 (CAPTURE_VOICE_COMMUNICATION_OUTPUT); support is best effort. Codecs: Opus, AAC, HE-AAC.
- **Samsung quirks it notes:** OEMs have broken `onCallRemoved` before (BCR), and some set the PhoneAccountHandle to null in some states. ERI's registry does not depend on either: it stops on «no active or held call».
- ERI already follows the same route (§189.8): a Shizuku UserService as shell with UPLINK+DOWNLINK and VOICE_CALL fallback. Its source plans stay smaller on purpose.

**Wi-Fi calling cannot be recorded.** The owner confirmed it: on VoWiFi (IMS over IWLAN) the call audio does not go through the capture path. Detection: `Call.Details.PROPERTY_WIFI` for ERI's calls as the default dialer, and `TelephonyManager.voiceNetworkType == NETWORK_TYPE_IWLAN` in secondary-dialer mode. The only way to record is to **move the call to the mobile network**:

- **How:** switch Wi-Fi calling off for the call's subscription through the Shizuku shell. `ImsMmTelManager.isVoWiFiSettingEnabled` is public. `setVoWiFiSettingEnabled` is a system API (MODIFY_PHONE_STATE, held by the shell), called by reflection in the app_process. IMS then hands the call over to LTE. **This works only if the operator supports IWLAN→LTE handover; otherwise the call drops.**
- **During a call:** «Registra» on a Wi-Fi call shows «La chiamata è via Wi-Fi»:
  - **Shizuku can switch:** the dialog warns that the call may drop and offers «Passa alla rete cellulare». ERI then waits up to 12 s for the call to leave Wi-Fi and starts recording, or says «ancora via Wi-Fi: non registrata».
  - **Shizuku off or refused:** only the explanation, «spegni le chiamate Wi-Fi nelle impostazioni prima delle chiamate da registrare».
- **Before an outgoing call** (setting «Rete cellulare per le chiamate registrate», off by default, device-bound): if the auto-record rule will record the call and Wi-Fi calling is on, ERI switches it off, waits 1.5 s for IMS to re-register, then dials. If the state is unknown (Shizuku off), it never toggles blindly. Incoming calls arrive already on Wi-Fi, so for them only the mid-call question applies.
- **Restore, reliably:**
  - the subscriptions switched off are persisted with `commit()` **before** switching;
  - they are switched back on when the calls end (InCallService);
  - and again at the next app start (3 s after Shizuku's binder arrives), so a crash or a kill never leaves Wi-Fi calling off.
- **Not exercised on the owner's phone.** Nothing was toggled during development. Whether the shell may call `setVoWiFiSettingEnabled` on One UI 9 / SDK 37 is unknown until tried. If it is refused, ERI shows the «non registrabile» explanation and changes nothing.

**Tests:** `WifiRecordTest` covers record / ask / cannot, and «switch before the call only when all agree». In particular: never when the state is unknown, never when it is already off, never with the person's switch off.

**SIM chip on the Fold (p2.5 feedback).** With FR usable and IT «solo emergenze», the chip did not show. Telecom's `getCallCapablePhoneAccounts` leaves out a SIM that cannot place calls, so ERI saw a single SIM. Now:
- the list also includes the active subscriptions (`SubscriptionManager`) that have no call-capable account, as unusable with their reason;
- the chip shows whenever the phone has two SIMs, labelled with the chosen SIM, or the one a call would use («FR · auto»);
- a tap opens a picker: auto, then each SIM; the unusable one is greyed with its reason and cannot be picked.

Tests: `SimChipTest` (visibility with one unusable SIM, label, no duplicate of a subscription that has an account).


### 189.27 Recording other apps' calls, without an overlay (2026-11-09, branch `feat/eri-dialer-voip`)

The owner's pain with ShizuCallRecorder: it floats a button over **every** call (Teams, WhatsApp, cellular). **ERI never draws an overlay.** He will turn ShizuCallRecorder off. In ERI:

- **Cellular calls** are recorded only from the «Registra» button in ERI's in-call screen and the auto-record rules of §189.21 — never a floating button.
- **Other apps' VoIP calls** (Teams, WhatsApp, Meet, Signal, Telegram, Zoom, Skype…): a quiet notification, opt-in.

**Detection** (`VoipMonitorService`, a foreground service — type `specialUse` — with a silent, `IMPORTANCE_LOW`, `PRIORITY_MIN` notification; runs only when the person turns the feature on):
- It listens to `AudioManager.OnModeChangedListener`. `MODE_IN_COMMUNICATION` (3) is a VoIP call (as opposed to `MODE_IN_CALL`, a cellular one).
- The app on the call is read through the **Shizuku shell**: `activeVoipApp()` iterates `AudioManager.getActiveRecordingConfigurations()` and returns the client package of a non-system recording from a communication / mic source. A normal app sees that package redacted to null; the shell sees it. This is ShizuCallRecorder's idea (it uses a NON_UI InCallService bound through the `MANAGE_ONGOING_CALLS` app-op); ERI reads the recording configs instead, which needs no extra role. Without Shizuku ERI never guesses an app.
- ERI's own package and the dialers' are always ignored.

**What it offers** (`VoipPolicy`, pure, tested), per the person's per-app choice (`VoipPrefs`: ask / never; unknown apps default to never):
- **ask** → a quiet, non-heads-up, no-sound «Chiamata <app> · Registrare questa chiamata?» with a **Registra** action;
- **never** → nothing.
- **No «always» for VoIP** (owner's option A, 09/11): another app's call is recorded only when he taps «Registra». Automatic rules stay for cellular calls, per contact (§189.21).
- Tapping «Registra» turns the notification into «Chiamata <app> · ● Registrazione in corso» with **Ferma**. The notification is auto-dismissed when the call ends (the mode leaves IN_COMMUNICATION).

**Capture** (`startVoip` on the shell UserService): the shell holds CAPTURE_AUDIO_OUTPUT, so **REMOTE_SUBMIX** captures the device output (the other side's voice) with no MediaProjection and no consent, and **VOICE_COMMUNICATION** captures the own voice; the two are summed to one mono track (ADTS AAC, as §189.23 G12). Falls back to VOICE_COMMUNICATION alone, then MIC. (AudioPlaybackCapture matching `USAGE_VOICE_COMMUNICATION` would isolate the remote side better but needs a MediaProjection token; building one in the shell without consent is not done here — a possible refinement.) The recording goes to `/v1/calls` named `eri-telefono-voip-<ms>-<app>.aac`, with no number.

**Shizuku down** (it stops when USB is plugged/unplugged and at every reboot, §189.25): instead of «Registra», the quiet notification says «Per registrare avvia Shizuku» and opens Shizuku. ERI never nags more than once per call (one offer per IN_COMMUNICATION session). The same hint already shows on ERI's own in-call «Registra» button (§189.21).

**Settings:** ERI page → «Registra le chiamate delle altre app» (off by default; the monitor runs only while on), with a per-app ask/never list for the known apps.

**Honesty.** Nothing was tried on the owner's phone. Whether the shell can read the active recording configs' package, and whether REMOTE_SUBMIX carries a VoIP call's remote audio, is device-dependent and must be verified on the Fold (One UI 9 / SDK 37). If `activeVoipApp()` returns null, ERI simply offers nothing — it never draws an overlay and never guesses.

**Tests:** `VoipTest` — own/dialers never offered, per-app ask/never, a stale «always» read as ask (never records by itself), system dialer never, mode detection, app-of-recording picking the non-system package.

### 189.28 The SIM chip, again: like Samsung, from every source (2026-11-09)

After p2.6 the chip was still missing on the owner's Fold. Samsung's dialer shows «FR» under the keypad even with the IT SIM deactivated. Two causes, both fixed without guessing:
- **Rule:** the chip was shown only with two SIMs. With IT deactivated, Telecom lists only FR's call-capable account, and a deactivated SIM is not in the *active* subscriptions either, so ERI saw one SIM. Now the chip shows **whenever the phone has a SIM** (`SimPicker.showChip` = non-empty), labelled with the SIM a call will use («FR · auto») or the chosen one.
- **Sources, merged by subscription id / slot** (`PhoneCalls.simSources`):
  - `TelecomManager.getCallCapablePhoneAccounts`;
  - `getAllPhoneAccountHandles` (system API: tried, usually refused);
  - `SubscriptionManager.getActiveSubscriptionInfoList`;
  - `getAvailableSubscriptionInfoList` (system API: tried) and `getAccessibleSubscriptionInfoList`;
  - `TelephonyManager.getActiveModemCount`: each slot with no subscription at all is shown as «SIM n · disattivata».
  - An entry without a call-capable account is never pickable.
- **Picker:** auto, then every slot; inactive / emergency-only ones greyed with their reason.
- **Diagnostica SIM** (ERI page, debug builds): prints what each source returned, ids masked, for a screenshot if the chip still misbehaves. The same lines go to logcat (tag `EriSim`).
- The chip sits in the chips row under the number, outside the suggestions list, so it is visible whether the suggestions are open or collapsed.

**Tests:** `SimChipTest` (one SIM is enough, no SIM no chip), `SimSlotsTest` (a deactivated slot listed as off, never picked, label).


### 189.29 No platform refusal crashes the app; first-launch onboarding (2026-11-09, branch `fix/phone-security-audit`)

p2.7 (1.0.1434) crashed at launch on the Fold. On SDK 37, `TelecomManager.getPhoneAccount` threw a SecurityException because READ_PHONE_NUMBERS was missing, and the exception escaped the reload coroutine. old PR 186 declared READ_PHONE_NUMBERS and requested it at runtime. This audit makes the whole class of bug harmless:

- **One guard for platform reads** (`Safety.orElse`): a SecurityException or any RuntimeException becomes a fallback value and a log line. It covers the SIM list (`sims()`), the contacts and the call log (`PhoneProvider.contacts/recents`), and WhatsApp's contact row. The other platform reads were already inside `runCatching`: RoleGate, Blocker, CallWatch, the Telecom handles, WifiCallingGuard, ContactsWriter, the SafeCallScreen labels.
- **Calls:** `PhoneCalls.execute` turns any RuntimeException into «Impossibile avviare la chiamata»; it never crashes.
- **Emergency fallback:** the system dialer first, then Telecom. Each attempt is guarded; if both are refused, it logs the error.
- **Coroutines:** every PhoneViewModel coroutine and the T9 pipeline run under a `CoroutineExceptionHandler`, which logs and degrades the screen (it shows what it has). The container's background scope has one too.
- **Test:** `SafetyTest` fakes the Fold's refusing SIM source (SecurityException «… READ_PHONE_NUMBERS»): the result is an empty list, logged once, no crash.

**Onboarding as in the other apps.** On the first launch without a profile, the onboarding opens, as in ERI Chat, Note and Task. «Indietro» skips it once, since the phone works without a profile, and the ERI page keeps «Collega ERI». The «Usa il profilo di ERI Brain» button (core:onboarding `ImportSharedProfile`) shows only when the ERI Brain it can talk to is installed. A DEBUG ERI Telefono (`….phone.debug`, family debug key) cannot pair with the RELEASE ERI Brain the owner uses: different signature permission. The pair works with the **release** ERI Telefono, which the tag release already builds and signs with the release key (`eri-phone-<version>.apk`, alongside the other four apps).

### 189.30 p2.8: the simulator page, the dialer's own pill, real orb levels, motion (2026-11-09, branch `feat/phone-p28`)

**Simulator page (debug only).** Four fixes from the owner's screenshots:

- **Readable text.** The page set no background and no text colours, so it showed Material's black text on the dark window. It now uses the design system (`BrainTheme` colours, `BrainCard`, `BrainButton`) in both themes.
- **The account must be enabled first.** Android refuses every scenario («This PhoneAccountHandle is not enabled for this user!») until the person switches on «ERI simulatore» once. The page reads the flag at each resume (`getPhoneAccount`, else «is it call-capable»). While the account is off, it shows a step card (Impostazioni → Account per le chiamate → attiva «ERI simulatore») with a button to that page, and disables the scenarios. On builds that refuse to say whether the account is on, the buttons stay enabled, and the first «not enabled» refusal turns the card on instead of showing a toast.
- **Why Samsung's screen appears.** Telecom shows every call on the in-call screen of the DEFAULT phone app, whoever created the call. The page says so. «Prova come telefono predefinito» asks for ROLE_DIALER through Android's own dialog.
- **The way back.** While ERI holds the role, a card stays at the top: «anche le chiamate VERE ora passano da ERI», with «Torna a Samsung» (the system's «App predefinite» page). The rules live in `SimulatorGate` (pure, tested).

**The dialer's own pill (server + ERI Brain + ERI Telefono).**

- **ERI Telefono.** A long press on the orb (keypad, call screen) still starts ERI Brain's trampoline with `EXTRA_ASSIST_PROFILE = "phone"` and the number on screen. It now also gives a haptic.
- **ERI Brain.** `AssistLaunchActivity` leaves a `PillRequest`. Only known profiles are accepted, the number keeps only dial characters, and the request is valid for 15 s, once. The next pill shown takes it and keeps it until it is hidden. Its turns send `context.profile = "phone"` and `subject_number`. The side key and the widgets find no request, so they get the normal pill.
- **Server.** `assist/pill_profiles.py` defines a closed profile:
  - **Server tools:** `ask_brain`, `remember`, `journal_note`, `contact_info`, `task_list`, `task_add`, `calendar_list`, `calendar_free`, `calendar_add`.
  - **Phone tools:** `call`, `send_sms`, `contacts_search`, `read_notifications`, `calendar_events`, `calendar_create`. The new `start_turn(device_allowed=…)` filters them.
  - **Context block:** a `[Pill: …]` line, with the number on screen.

  It is a closed `allowed_tools` set (§180: no packs, no per-client offers), so the block stays small and first audio stays fast (§180.7). `profile` and `subject_number` belong to their `context` message: `ws.py` drops them before each update, so a later plain pill on the same connection is normal again. WhatsApp sending has no tool today; the pill can call or text.

**The orb with the real voices, without recording (opt-in).**

- **What it measures.** The Shizuku service gains `startMeter`/`stopMeter`. They open the same call sources as recording (uplink/downlink, else VOICE_CALL) and send only levels, about 16 a second. There is no encoder and no file in that path, so nothing of the call can be kept.
- **When it runs.** Only during an active call, and only while nothing records (a recording takes the sources and sends its own levels). The default dialer follows Telecom; the secondary dialer follows the system call state.
- **The switch and the label.** «Orb con le voci vere» in ERI's settings, off by default. The call screen's badge then says «IN CHIAMATA · VOCI VERE · NON REGISTRA». Without Shizuku the waves stay stylised, as before.

**Motion, haptics, halo** (`ui/Motion.kt`; rules in `domain/CallMotion.kt`, tested):

- **Entry.** The call screen is another activity, started by Telecom, so there is no shared composition. Instead, the keypad's call button and the contact avatars record their place on screen (`CallOrigin`), and placing a call arms it. On a spring, the call screen's orb grows out of the call button, and the header avatar flies in from the avatar the call came from. With no origin (an incoming call), the orb scales in. The secondary dialer's live screen scales its orb in too.
- **Incoming call.** The orb, the avatar's glow and the swipe thumb swell at the ring's rhythm («drin-drin», pause; `RingPulse`). Answering is by swipe: right to answer, left to decline, firing past 60 % of the track. Below that the thumb springs back. Crossing a threshold gives one tick; answering gives CONFIRM and declining REJECT. TalkBack gets «Rispondi» and «Rifiuta» as actions.
- **Keypad.** A press squeezes the key on a spring and lights it with the orb's lilac, with a lilac ripple; the call orb squeezes too. Haptics: CONFIRM when the call connects, REJECT when it ends, LONG_PRESS on the orb.
- **Reduce motion.** With «Rimuovi animazioni» (animator scale 0) nothing moves: no pulse, the entry is immediate, the halo stands still and the swipe snaps back.
- **Photo halo.** Contacts with a photo (lists, favourites, T9 hits, the contact sheet, the call screen through `PhoneLookup`) show it inside a thin ring in the orb's palette (amber → lilac → aqua). The ring uses the theme's accents: the darker light-theme ones meet contrast on white, and the glow is softer in the light theme. The big avatars (sheet, call screen) turn the ring slowly and glow. Contacts without a photo keep their initials.

**Tests.** `SimulatorGateTest`, `CallMotionTest`, `PillRequestTest` (androidApp), `test_pill_profiles.py` (closed set declared, no stray tools, context line, the profile does not outlive its message).

### 189.31 Android Auto with ERI as the default phone app (2026-11-09, branch `feat/phone-p28`)

**What Android does (AOSP Telecom `InCallController`).** In car mode, Telecom binds the car's in-call UI (Android Auto declares `android.telecom.IN_CALL_SERVICE_CAR_MODE_UI`) instead of the default dialer's. The two sit in one swapping connection (`CarSwappingInCallServiceConnection`), so while Android Auto projects, ERI's `InCallService` is **not bound** and sees no calls. When the car disconnects, Telecom binds ERI again with the live calls. Missed-call notifications still go to the default dialer (`ACTION_SHOW_MISSED_CALLS_NOTIFICATION`).

**Checked and kept:**
- **No car-mode UI.** ERI declares only `IN_CALL_SERVICE_UI` (and `IN_CALL_SERVICE_RINGING=false`: Telecom rings). It never declares `IN_CALL_SERVICE_CAR_MODE_UI`.
- **No screen of its own in car mode** (G21): `CarMode.active` checks `UiModeManager.currentModeType == UI_MODE_TYPE_CAR` before every `openScreen`.
- **No audio routing of its own.** No `setMode`, no SCO, no communication device. The route changes only when the person taps Altoparlante/Bluetooth, through `InCallService.setAudioRoute`.

**Fixed in p2.8:**
- **Incoming call in car mode** (any car mode in which ERI stays bound, e.g. a car launcher). The notification goes to a new LOW channel, `calls_incoming_car`: silent, no heads-up, no full-screen intent. Before, it was the HIGH channel with the full-screen intent, which put ERI's ringing screen on the phone and, after the call, «Dopo la chiamata».
- **Car mode starting mid-call.** Unbinding with live calls used to mean «Telecom took the call» (G17): the recording was stopped and discarded. In car mode it now means «Android Auto took the call UI». The recording goes on, and only the orb meter stops.
- **The shell ends recording with the call.** The recording and the meter in the Shizuku service stop themselves after two idle `TelephonyManager` checks a second apart. They no longer depend on ERI being bound, and this also covers a lost unbind. Then the usual upload follows, while the app's process is alive.
- **No phantom after-call screen.** An InCallActivity that was open finishes quietly when its calls go away (`lostControl`). Nothing reopens it in car mode.

**Calls from the car keep the contact's channel and SIM** (ERI Chat's car call §172, ERI Brain's pill):
- **The `call` tool.** It gains an optional `via` (`cell`, `whatsapp`, `whatsapp_business`, `whatsapp_clone`: the server's `phone_contact_channels` values), used only when the person names the channel. The confirmation says «Chiamo Anna su WhatsApp?».
- **The hand-off.** When ERI Telefono of the same build type is installed, both apps hand the call to it with the ordered broadcast `io.github.enricof64.eri.action.PLACE_CALL` to `PlaceCallReceiver`. The receiver is protected by the family signature permission. ERI Telefono resolves the channel (`via`, else the contact's synced choice; «chiedi» → main WhatsApp) and the SIM (the per-contact SIM, else the system's, never an emergency-only SIM) with `ExternalCall`, which is pure and tested.
- **Cellular calls** go through `TelecomManager.placeCall` with the SIM's handle, so Android Auto shows them.
- **WhatsApp calls** need an activity, which an app may not start from the background. The Shizuku shell starts it (`openWhatsAppCall`, only a contacts data row of WhatsApp's call types). Without Shizuku, the answer says so, and ERI offers a normal call. A named WhatsApp that is not available also fails instead of becoming a cellular call. The clone has no call row ERI can open: refused, with the reason.
- **Without ERI Telefono**, calls work as before: ACTION_CALL on the phone, the car's dialer in the car. A named WhatsApp is refused with the reason.
- `PHONE_PACKAGE` (BuildConfig) and a `<queries>` entry in ERI Brain and ERI Chat. The CALL description grows by ≈130 characters (the P2 block cap is now 3,550 characters).

**Limits (honest):**
- **Not verified on a head unit or DHU here.** Whether Android Auto shows a WhatsApp call started by the shell is not known; to check in the car (checklist 27).
- **No auto-recording while projecting.** A call that STARTS while Android Auto projects is not auto-recorded: ERI is not bound, and no ERI component runs to see it. A recording started before projecting continues.
- **Upload needs the process.** If Android kills ERI Telefono's process during a long projection, the recording file stays in the app's storage and is not uploaded (no recovery of orphan files yet).

**Tests.** `ExternalCallTest` covers:
- the channel: `via` vs the contact's choice, and «chiedi»;
- cellular calls through Telecom with the SIM;
- WhatsApp: the shell or a reason, and never a silent cellular call when named;
- the clone, the chat and emergency numbers refused;
- the shell allowlist and its exact command.

`PhoneToolsTest.callNamesItsChannelOnlyWhenAsked` checks the optional enum and its values. `specsAreDeterministicAndOrdered` checks the new cap.

### 189.32 p2.9: calibrated waves, a once-only after-call sheet, a clean caller brief, the contact page, the ring (2026-11-09, branch `feat/phone-p29`)

The owner's first real call with v1.0.40 drove this round.

**The waves.**
- **Which mode was active.** The badge said «ONDE STILIZZATE», so the waves were the stylised animation, with no real level at all. Either the meter was off (it was opt-in and off by default), or Shizuku was not running or not allowed at the start of the call. The movement of «Tu» was the animation's turn-taking, not his microphone.
- **The meter is on by default for recording users.** It now also runs when call recording is on, since that person already allowed Shizuku capture.
- **Why stylised, on screen.** The client keeps a `MeterStatus` (OFF / NO_SHIZUKU / STARTING / LIVE / FAILED / RECORDING), logs it, and shows the reason under the badge while the waves are stylised.
- **A stalled meter retries.** If the modem gives no audio for 2 s, the meter tries again up to 3 times per call.
- **Per-channel calibration** (`LevelCalibrator`, for both meter and recording levels). The downlink reaches the shell far quieter than the microphone, often 15–25 dB, so raw dBFS left the other side flat. Each channel gets:
  - a noise floor that rises slowly and falls at once;
  - a peak with fast attack and slow decay;
  - the level normalised between the two;
  - a VAD with a minimum visible height (0.28) while that side speaks.
- **Stylised waves** keep the listener's back-channel always visible (0.08–0.26, was 0.12 on half the turns).

**After the call.**
- **Never over black.** The sheet shows over an ERI backdrop: the ended ring, the name, the number, «Chiamata terminata · durata».
- **One «Salva».** Pick Ricorda / Task / Nota contatto, then press «Salva»; the keyboard's Done saves too. On success a toast confirms and the sheet closes. «Non ora» closes it.
- **Once per call.** `AfterCallLedger` marks the number when the sheet closes, which is after the call's start, so a quick callback still gets its own sheet. As the default phone app, the main screen no longer offers its own sheet for calls that go through Telecom (WhatsApp calls never do, so their sheet stays on the main screen). No sheet is offered for a call that was already handled. The backdrop's duration is fixed at the end of the call.
- **«Collega ERI» was wrong.** The call screen's ViewModel set `connected` only in `reload()`, which it never ran, so the buttons were disabled. `connected` now follows the profile store.

**The caller brief (server).**
- **What it is.** `caller_card` adds `contact.brief` (`assist/caller_brief.py`, no model call): at most 3 short Italian lines.
  - The last interaction with a relative date: «Sentiti un mese fa: …».
  - «Da fare: …», at most 2 titles plus the count of the rest.
  - One fact: the description, else the first clean sentence of a note.
- **Cleaning.** It strips HTML, `[tag …]` prefixes, «Fatti dalla cronologia …» headers and provenance sentences («Estratti … fusi il …, approvati …»).
- **On the app side.** It shows the brief. For an older server it applies the same cleaning (`BriefText`), so raw Brain text never reaches the call screen.

**The contact page.** «Scheda contatto» on the expanded card opens a full page over the call:
- the brief and its numbers and e-mail;
- open tasks, what ERI knows (cleaned notes) and the last interactions;
- reminders and tags;
- «Modifica», which opens the contact's editor.

Back returns to the call with keypad and controls as they were. The call never stops. The page closes by itself when a call waits, a post-dial or SIM prompt appears, or the call's state changes, and the proximity sensor stays off while it is open.

**The ring instead of the big orb** (`CallRingAvatar`, `CallRing`). The contact's photo (or initials, 200 dp) sits inside a ring in the orb's palette:
- an arc sweeping round while dialling or ringing, swelling with the ring rhythm;
- a pop (spring) when answered, then a full ring breathing with the voices (thickness and glow);
- amber and still on hold;
- red when the call failed (busy, error/unreachable, restricted, «other») and for a likely-spam caller;
- fading on hang-up.

A long press still opens the pill, and the entry still grows out of the call button or avatar. The secondary dialer's live screen uses the same ring. «Rimuovi animazioni»: no sweep, no pop, no spin.

**Tests.**
- `P29Test`:
  - a quiet downlink shows when it speaks; silence stays low; speech has a minimum height;
  - the stylised listener is never flat;
  - the ring states;
  - the sheet is offered once;
  - raw Brain text is cleaned, and the server brief is preferred.
- `test_caller_brief.py`: cleaning, relative dates, three clean lines, empty data, cut on a word.

### 189.33 p2.9: the whole contact on the contact page, linked apps, the SIM segment (2026-11-09, branch `feat/phone-p29`)

The owner compared our «Mamma» sheet with Samsung's contact detail: ours was too thin.

- **Every field of the aggregated contact.** `ContactReader.read` reads the data rows of ALL its raw contacts (Google, DAVx⁵, WhatsApp, SIM…), the favourite flag, the photo, the group titles and the accounts. `ContactViews.from` (pure, tested) turns them into sections:
  - numbers with label (custom labels too), each with call / SMS / video call (Telecom, `EXTRA_START_CALL_WITH_VIDEO_STATE`); the same number from several accounts is shown once;
  - e-mail (compose), addresses (maps), important dates (birthday, anniversary…);
  - work (title · department · company), websites, relations, groups, notes;
  - «Salvato in» (the accounts of origin).

  Empty sections are hidden. The header keeps the photo in the halo, with nickname and work under the name.
- **Linked apps** (like Samsung's connected profiles). They come from the WhatsApp sync adapters' data rows:
  - one row per variant where the contact is registered: `vnd.com.whatsapp.{profile, voip.call, video.call}` and the same with `.w4b`;
  - «WhatsApp» / «WhatsApp Business» with Messaggio · Chiamata · Videochiamata, each opening that exact app on that row (VIEW on the row URI with its mimetype and package), only the actions whose row exists;
  - no row for an app where the contact is not registered.
- **The Dual Messenger clone (decision).** Its contacts live in Android user 95, invisible to user 0's provider. A «WhatsApp 2» row is shown only when a clone exists AND the contact is on main WhatsApp (most often the same number). It offers chat only: Shizuku opens wa.me in user 95 (§189.17), else the clone's main screen. A call needs its row, which ERI cannot see.
- **Page actions.** Preferiti on/off (`Contacts.STARRED`), «Condividi contatto» (the system's vCard of the lookup key: every account's data), Modifica / Elimina / Blocca as before. «Cosa sa ERI» shows the clean brief (§189.32), never raw Brain text.
- **The SIM segment followed the tap only after reopening.** The sheet read `SimStore.simFor` once. It now observes `SimStore.choices`, so the segment changes at once. «Chiama con» was already observed (`ChannelStore.choices`).

**Tests.** `ContactViewTest`, with an invented contact:
- each field once with its label (custom label, birthday, work, composed address, groups, accounts);
- the Google and WhatsApp copies of a number shown once;
- linked apps only where registered, with their exact rows;
- Business with chat only;
- the clone row only next to main WhatsApp.

### 189.34 p2.10: a UI pass from the owner's first real call — the meter, the ring, the after-call gap (2026-11-09, branch `feat/phone-p2-10-ui`)

The owner's feedback came from two screenshots of a real call with «Carol», not a simulator.

- **The meter stopped scrolling.** `DualWave` drew `LevelHistory`, newest bar on the right — exactly the classic iPhone in-call wave, and exactly what gave the owner motion sickness. It is now `LevelBars` (§189.34, `InCallMotion.kt`): a fixed number of bars that never change position, only their height follows the level, each with a small per-bar phase so they don't move in perfect lockstep — the Dynamic Island pill, not a treadmill. `LevelHistory` stays (still used nowhere outside its own test) in case another screen wants a real scroll.
- **The duplicate name under the meter.** `DualWave` labelled its upper half with the caller's first name, directly under the name already shown large above it. Dropped; only «Tu» labels the lower half now. Call sites in `CallScreen.kt` and `InCall.kt` updated.
- **The squashed photo and the invisible ring, one cause.** `CallRingAvatar` asked for a fixed 200/220dp `Modifier.size`, inside a `Box(Modifier.weight(1f))` that — on a crowded screen (badge, meter-reason line, caller card, phase, waves, two control rows, the recording-off line, the end button) — could be shorter than that. `size()` then coerced to the available height, not the width: the photo became a stadium, not a circle. Both call sites now use `BoxWithConstraints` and clamp the diameter to `min(preferred, maxWidth, maxHeight)`, so it is always square. Separately, `CallScreen`'s orb wrapper had its own `.clip(CircleShape)` at the box's exact radius, which cut off most of `CallRingAvatar`'s own breathing glow (drawn out to 1.08–1.26× the radius on purpose) — removed; the photo already clips itself, the ring needs the room past its radius to be seen reacting to the voices.
- **The after-call black screen.** Between the last call disconnecting and the after-call sheet appearing, `InCallActivity` rendered nothing for the whole G16 end-delay (up to 5 s, 2 s on a normal remote hang-up) while `calls` was empty and the sheet state (`after`) was still null. New pure `CallModel.afterCallView` (tested, `GapsTest`) says what the screen must show at every stage (on a call / the backdrop alone / the backdrop with the sheet / nothing, only when Telecom took the call away or none was ever placed); `AfterCallBackdrop` now renders the instant `calls.isEmpty()`, independent of whether the sheet has decided to join it.
- **A dead end on the meter's own reason.** `MeterStatus.NO_SHIZUKU` said why the waves were stylised but gave no way out. The line is now tappable (`CallScreen`), launching Shizuku the same way the recorder's own «avvia Shizuku» help already does.
- **Not done: the decorative shapes "covering stuff" at the top.** Not found inside `app-phone`. The likely source is `CallerCard` (`androidApp/.../calls/CallerCard.kt`, P7a): a `TYPE_APPLICATION_OVERLAY` "Assist pill" window drawn over the call screen, from before `CallScreen`'s own caller card (§189.32) existed. `androidApp` is outside this round's scope — flagged for a separate decision (most likely: retire the P7a overlay now that the call screen has its own card) rather than guessed at here.

**Tests.** `InCallMotionTest` (`LevelBars`: fixed positions, rises with the level, settles to near-zero at silence, deterministic for a seed); `GapsTest` (`afterCallView`'s four cases). Not verified on a real device this round (none available here) — the owner should re-check the ring, the photo and the meter on the Fold 8 before this merges.

### Recordings left on the phone, the never-record list, the assistant call screen

- **Failed uploads are retried, then dropped.** A recording whose upload failed stays in the app's private recordings folder together with a small details file (number, direction, duration). At app start and every six hours with a network (WorkManager), `RecordingBacklog` decides per file: retry when it is recent and has its details; delete when older than three days, when it is too short to be worth sending, or when its audio is gone; never touch the recording in progress or one under two minutes old. A recording that ends in an error with next to no audio is deleted at once. Older files without details are not guessed at: they age out. Logs carry counts only.
- **Never-record list freshness.** The list is refreshed at app start, in the same six-hourly job, and whenever the app screen loads its lists. It is not fetched at the start of an incoming call: the answer would arrive after the auto-record decision, so a contact flagged in the last few hours may still be recorded on the phone until the next refresh. The server side stays the guard: it excludes a call when ANY contact sharing the number is flagged.
- **Assistant call screen.** Leaving the screen (Home, Recents, screen off) ends the voice session in `onStop`, which releases the microphone and audio focus.
- **Open (owner decision pending):** whether and how the other party is told that a call is being recorded. Nothing is spoken or shown to them today.
