## 716. ERI Phone: the missed-call notification outside the app (2026-11-28, branch `fix/phone-missed-notif`)

Report: «outside the app I see nothing» for a missed call. What the code already did (SPEC §189.G3): as default dialer, ERI Phone posts the notification when Telecom sends `ACTION_SHOW_MISSED_CALLS_NOTIFICATION` (`MissedCallsReceiver`), on channel `calls_missed` («Chiamate perse»), with «Richiama» and «Messaggio». Three things could leave the screen empty, and this section closes the ones the app controls:

- Telecom only sends that broadcast to the **default** dialer. If the role is not ERI's, ERI Phone cannot show anything (Samsung Phone owns the call, `role_off`). Not fixable in code: see the instructions in the PR.
- `POST_NOTIFICATIONS` denied or the channel muted: `CallNotifications.missed` returned silently. It now logs a line (no number) and ERI settings already warn «notifications off» when default.
- The broadcast not arriving or arriving late.

### 716.1 Contract

- Fallback: when an incoming call ends with `DisconnectCause.MISSED`, `EriInCallService` schedules `MissedFallback` 4 s later. If no missed-call notification (id 4102) is showing by then, it posts one with the unread missed count from the call log (at least 1; number and name only when it is a single call). Telecom's later broadcast replaces it on the same id, so there is never a double. The number is kept in memory only, never logged.
- Tap on the notification opens Recenti already on the «Perse» filter (`MainActivity.EXTRA_MISSED_ONLY` -> `RecentsFilterRequest`). «Richiama» and «Messaggio» stay.
- The lock screen shows only «N chiamate perse» (public version), not who.
- The notification goes away when Recenti is shown (`markMissedSeen`), when «Richiama» is used, and when the person swipes it (Telecom's delete intent, as before). One notification carries the count instead of several grouped ones.
- Do Not Disturb is the system's: the channel is `IMPORTANCE_DEFAULT`, no bypass.

### 716.2 Tests and what is verified

- `:app-phone:testDebugUnitTest`, `:app-phone:lintDebug`, `:androidApp:compileDebugKotlin` in the `android-dev` container.
- `MissedFallbackPolicyTest` covers the post-or-not decision (`MissedFallbackPolicy`). The Android glue (`MissedFallback`, the receiver) needs Telecom and a call log: no harness here. Not verified on a real phone.

### 716.3 Who may send the broadcast (2026-12-22, branch `fix/missed-calls-receiver-export`)

`MissedCallsReceiver` was `exported="true"` without a sender permission, so any installed app could send `SHOW_MISSED_CALLS_NOTIFICATION`. The code already ignored it unless ERI Phone is the default dialer and only fired system-created PendingIntents, but the door was open. The sender is Telecom (`MissedCallNotifierImpl`, system uid, explicit package of the default dialer; AOSP's own Dialer declares the receiver exported too). It cannot be `exported="false"` with confidence on every OEM, so the receiver now requires `android:permission="android.permission.MODIFY_PHONE_STATE"`: Telecom holds it, third-party apps cannot. The fallback in 716.1 (`MissedFallback`, no broadcast) is unchanged. Test: `MissedCallsManifestTest` (the manifest keeps the permission and the exported flag); real delivery from Telecom needs a phone.
