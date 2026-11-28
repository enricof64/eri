## 715. ERI Phone: the missed-calls badge clears (2026-11-28, branch `fix/phone-missed`)

Report: «the missed-call dot on Recenti never goes away». Cause (certain, from the code): the tab badge was `Recents.missedCount(recents, now - 24h)`, a pure time window over the call log. Nothing in it knew that Recenti had been opened, so it stayed lit for 24 hours whatever the person did. The only «seen» logic (`markMissedSeen`) ran for the default dialer only, wrote the system call log, and never touched the badge.

### 715.1 Contract

- `Recents.unseenMissed(calls, seenAtMillis, now)` is the badge: missed calls of the last 24 h that are newer than `seenAtMillis` and have no later answered call (outgoing or incoming, duration above 0) to or from the same number (matched with `PhoneNumbers.same`). Calling back therefore clears that number even if Recenti was not opened. Numbers too short or hidden to match stay counted until seen.
- `seenAtMillis` is a local timestamp (`SharedPreferences` `phone_missed_seen`, key `seen_at`); no number or name is stored. `PhoneViewModel.markMissedSeen()` sets it and runs for every user of the app, default dialer or not; the default dialer additionally marks the call log read and cancels Telecom's notification as before.
- It fires when Recenti is shown, and again when a newer missed call appears while it is shown (the app resumed on Recenti). The «Perse» filter lives inside Recenti, so it is covered.

### 715.2 Tests and what is verified

- `RecentsTest.unseenMissedClearsWhenSeenOrCalledBack`: seen watermark, 24 h window, call back in another number format, unanswered outgoing ring does not count.
- `:core:phone:testDebugUnitTest`, `:app-phone:testDebugUnitTest`, `:app-phone:compileDebugKotlin`, `:androidApp:compileDebugKotlin` in the `android-dev` container.
- Not verified: on a real phone. Not done on purpose: reading `CallLog.Calls.IS_READ` for the badge (it needs READ_CALL_LOG only but the system dialer may mark things read elsewhere; the local watermark is deterministic).
