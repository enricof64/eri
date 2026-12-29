## 1009. ERI Phone: WhatsApp calls answered and placed, in Recenti (2026-12-29, branch `phone-wa-calls`)

§896 listed only missed WhatsApp calls. This adds the calls the person answered or placed, with start, duration, direction, name, voice or video.

### 1009.1 Two sources, the system first

1. **The system call log (native).** From Android 16.1 (API 36.1) and 17, a VoIP app that uses Jetpack core-telecom and registers the `ACTION_CALL_BACK` intent is logged by the system («unified call history»); a dialer reads those rows with the `include_voip_calls` query parameter (`CallLog.Calls.CONTENT_URI_WITH_VOIP_CALLS` on 17). `PhoneProvider.whatsAppVoipRows` asks for them and keeps only rows whose calling account is WhatsApp's and that the normal log does not already hold. Older systems ignore the parameter, so the list is simply empty there. No extra permission (the call-log one Recenti already needs), no opt-in switch: it is the system's own record. Whether WhatsApp has adopted this on a given phone is not under our control.
2. **WhatsApp's call notifications (fallback).** Through the same opt-in notification access as §896, `WaCalls` follows WhatsApp's ringing notification and its «ongoing call» notification (category `call`, with the in-call timer): the timer's start is the answer time, the notification's removal is the end, the duration is the difference. **Direction**: a ring for the same name in the previous 120 s makes the call *received*, otherwise it is *placed*. A placed call that never showed its timer gets no duration (never a made-up one). The state of a call in progress is kept in the store, so a restart of the process loses nothing.

Both layers meet in `PhoneViewModel.reload`: notification-derived rows within 120 s of a system row with the same direction and name are dropped (`WaCalls.withoutSystemDuplicates`).

### 1009.2 One call, one row

- A «missed» trace stamped inside the span of an answered or placed call of the same person is that call (`WaCalls.dedupe`); the same missed notification posted twice within 10 s is one row.
- Packages: WhatsApp and WhatsApp Business. The Android user is part of the notification key, so a second copy (dual messenger) keeps its own calls.

### 1009.3 Who it was

The notification has only a display name. A row is linked to an address-book contact only when exactly one contact has that name (case and spacing aside, `WaCalls.link`); with two or none it shows the bare name and the info button opens WhatsApp.

### 1009.4 What is kept, what is shown

- Kept on the phone only (`WaMissedStore`, 200 rows, 60 days): name, time, duration, direction, voice or video, package. Never a message; calls only; nothing is sent anywhere.
- Row: direction icon, a second «WhatsApp» chat icon and the text «WhatsApp» / «WhatsApp video» in the metadata line (never colour alone; the line may take two lines at large font scales).
- Settings: the row «Chiamate WhatsApp in Recenti» / «WhatsApp calls in Recents» with a text state: on, off, or waiting for notification access. Switching it off also forgets any call being followed.

### 1009.5 Not verified / not covered

- The exact category and wording of WhatsApp's notifications per version, and whether a dual-messenger copy's notifications reach the listener, could only be checked against known phrases (unit tests with invented names), not on a phone.
- A call made while the switch or access was off is not recovered. A call that switches voice to video may appear as two rows.
- iOS: no equivalent.
