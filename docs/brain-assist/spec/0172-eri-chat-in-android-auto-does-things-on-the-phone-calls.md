## 172. ERI Chat in Android Auto does things on the phone: calls, messages, navigation, music, timers (2026-11-06, branch `feat/car-phone-tools`)

**Why.** The owner: «give ERI in Android Auto what the pill does — place calls, read messages, start the music and the navigation, timers — but from the call with the ERI orb». The car call of §170 had no phone tools at all. ERI Chat on the phone does not get them (only the car call). App only, no server change: the tools are announced in the call's `hello.device_tools` and run as `device_action`s (§1.6), like the pill's.

### 172.1 One implementation for both apps

- The pill's Android tools moved from `androidApp` to `core/assist` androidMain, package `io.github.enricof64.eri.assist.device`: `SetTimerTool`, `SetAlarmTool`, `OpenAppTool`, contacts / SMS / call (`ContactsTools.kt`), phone calendar (`CalendarTools.kt`, the ERI Agenda calendar filter is now a constructor argument), `NavigateTool` + `PlacesStore`, `MediaControlTool`, `SetVolumeTool`, `ReadNotificationsTool`, and the permission checks (`DeviceAccess`; ERI Brain's `DevicePermissions` delegates to it). The car's `CarNavigateTool` and `CarCallTool` moved to `assist.car`.
- The notification listener is the shared `EriNotificationListener`; each app declares its own subclass, because the access the person granted is tied to the component name: ERI Brain keeps `io.github.enricof64.eri.device.BrainNotificationListener` (unchanged name), ERI Chat adds `.car.ChatNotificationListener`.
- «Non disturbare» (`DndTool` + its alarm receiver) and the torch stay in ERI Brain. Its tools, order, texts and behaviour are unchanged.

### 172.2 The car call's tools (`CarPhoneTools`, core/assist commonMain; app-chat `car/ChatCarTools.kt`)

- Announced in a fixed order (prompt cache, append only): `set_timer`, `contacts_search`, `send_sms`, `call`, `calendar_events`, `calendar_create`, `navigate`, `media_control`, `set_volume`, `read_notifications`, `current_location` (§40, never offered to the model). Not in the car: `set_alarm` and `open_app` (an activity started from the background is dropped by Android), «Non disturbare», the torch.
- `call` and `navigate` go through the car (`CarContext.startCarApp`): the call is placed on the car's hands-free and shown by Android Auto's dialer; the navigation opens on the car screen (Waze when asked and installed, else the car's default app). The rest runs on the phone without a screen (content providers, `SmsManager`, media keys to the active media session, `AudioManager`).
- `read_notifications` («leggimi i messaggi»): sender (notification title), app, time and text of the recent notifications, read aloud by ERI; ERI's own notifications and ongoing ones (music, navigation) are skipped.
- `set_timer`: the server's `timer` card (§33) is the timer. In the car the phone is not on screen, so the Clock intent would be dropped: the call keeps the time itself and at the end says «Il timer «<label>» è finito.» (system TTS on the guidance channel + a car toast). The answer to the server stays honest (`ok: false`, «in the car: ERI says aloud …»), so the server's end notification is kept as well. With ERI Chat on the phone's screen the Clock timer is set as in the chat. A timer outlives neither the car session nor the app process.
- `current_location`: read without an ERI Chat screen on the phone (the person is talking to ERI), still behind the profile's «Condividi la posizione» switch.

### 172.3 Safety in the car

- **Confirmations**: whatever involves another person or writes data asks first — `send_sms` and `call` always (`alwaysConfirm`), `calendar_create` (medium risk, threshold medium). Reads and controls (contacts, calendar, messages, navigation, music, volume, timer) run directly: `read_notifications` is announced with risk LOW in the car (`CAR_RISK`).
- The question is the §82 voice confirmation of `AssistVoiceSession`: «Mando a Anna: arrivo tra 10 minuti. Confermi?» / «Chiamo Anna. Confermi?» said by the phone's system TTS on the voice-guidance channel (`CarCallVoiceConfirm` → `CarVoiceConfirmer.say`), the answer heard by the call's own car microphone and read by the server's speech-to-text (`POST /v1/app/transcribe`, nothing stored); «cambia il testo in …» edits the SMS. The car screen shows a `MessageTemplate` «Conferma» with the short question and «Conferma» / «Annulla» («Indietro» = «Annulla»); 60 s without an answer = nothing runs. Contact resolution and permission checks run BEFORE the question (§P2): a call that cannot start is never asked about.
- **Driver distraction**: nothing long on the car screen — the confirmation is ≤ 120 characters, the rows of §170 stay short (Android Auto trims them further while driving); message texts and calendar details are spoken, never listed.
- **ERI pauses during a phone call** (`PhoneCallPause`): an `AudioManager.OnModeChangedListener` (API 31, no permission); ringing / in a call / in a VoIP call → the voice session is interrupted (microphone closed, ERI silent, focus released) and the status line says «In chiamata · riprendo quando finisce»; back to normal → after 1.5 s ERI listens again. An incoming call pauses her the same way.

### 172.4 Permissions: «Abilita ERI in auto» on the phone

- ERI Chat now declares `CALL_PHONE`, `SEND_SMS`, `READ_CONTACTS`, `READ_CALENDAR`, `WRITE_CALENDAR` (telephony not required) and the notification listener service. Nothing is asked at start-up.
- **Impostazioni → ERI in auto** (`ui/CarSetupUi.kt`): what ERI can do in the car, one row per permission with its reason (microphone, phone, SMS, contacts, notification access, calendar) and «Attiva», one button «Abilita ERI in auto» for all the system dialogs, the notification access via its settings page, and the addresses of «casa» / «lavoro» (this phone only, for «portami a casa»). The settings row says «Pronta…» or how many are missing.
- In the car nothing can be granted: a tool without its permission answers `permission_required[<key>]` with the car's text (`CarPhoneTools.permissionMessage`: «… a auto ferma sul telefono apra ERI Chat → Impostazioni → ERI in auto …»), so ERI says what to enable and the call goes on. At the start of a car session a toast lists what is still off.

### 172.5 Limits

- Not verified on a head unit here (no DHU): whether the car microphone (`CarAudioRecord`) keeps recording while the navigation app is on the car screen. The session survives the switch (it lives as long as Android Auto is connected, the orb screen is back from the car's launcher); if the host stops the microphone in the background, ERI's voice still answers and a tap on «Parla con ERI» reopens it. To check in the car (README, step 7).
- No reply in WhatsApp or other messaging apps (the pill does not have it either): messages are read, answers go by SMS.
- «Start the music» sends play to the last media session (Spotify, YouTube Music…); it does not pick an app or a playlist.
- No alarms from the car; reminders remain the server's tools.

**Tests.** core/assist `CarPhoneToolsTest`: order and the tools left out, the same bytes twice, a missing tool skipped; `read_notifications` LOW; which tools confirm (also with a high threshold) and which run directly; dispatch with a fake prompt (a refusal runs nothing, no prompt = nothing risky); the car permission message on prepare and execute (stable head kept, no «Consenti», no «Confermi?» for a call that cannot start); other answers untouched; a message for every permission and the start hint; `PhoneCallPause` (ring, answer, hang up, ERI's call ended meanwhile, reset) and the audio modes; the «In chiamata» status line. `VoiceSessionTest` (session level, fake server/microphone/voice port): messages read without a question and an SMS confirmed by a spoken «sì»; a call without the phone permission answers at once with the car text; a spoken «no» places no call.

