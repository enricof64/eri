## 410. ERI Note on iOS: «Remind me» with local notifications (2026-11-19, branch `feat/ios-note-reminders`)

The P1 row «Remind me» of the iOS parity table (`docs/design/2026-11-16-ios-parity-note.md`, Update 2026-11-18). On Android a reminder is a server
record (SPEC §188.2, `/v1/note-reminders`) that the server turns into a push at the right time; iOS has no push on the free Apple account, so the
reminder is a **local notification** of the app on the phone that set it, plus the same server record whenever the phone can reach the server.
Nothing changes on the server; Android is unchanged (`PersonPrefsApi.noteReminders` only gained an optional `noteId`).

### 410.1 Contract

- **Where.** The ⋮ menu of an open note has «Remind me» (not on a read-only note). The dialog offers *In an hour*, *This evening at 18:00* (only more
  than 30 minutes before), *Tomorrow at 9:00*, *Pick date and time…* (Material date then time picker, 24 h), and lists the reminders already waiting for
  this note, each with «Cancel». A time less than a minute ahead is refused with a message.
- **Setting one.** The first time, iOS asks for permission to notify (alert and sound; no badge). The notification is scheduled with
  `UNUserNotificationCenter` (time-interval trigger, request id `eri-note-reminder:<id>`, `userInfo` = note key and time): it survives the app being closed and
  the phone restarting. With a connection and a note that is on the server, `POST /v1/note-reminders` records it too (Android and the web list it, and
  the server's own push reaches an Android phone). The dialog says which of three things happened: set on this phone and the server; **this phone only** (offline,
  note not on the server yet, or the call failed: the error is shown); or **saved but notifications are off** for the app (iOS Settings → Notifications → ERI Note).
  A reminder that exists only here has the id `l-…`.
- **Cancelling.** A `l-…` reminder is cancelled on the phone. One the server also holds needs the server (`DELETE /v1/note-reminders/{id}`, a 404 counts as
  done): offline the dialog says so instead of cancelling locally, because the next reconcile would bring it back.
- **Reconcile («pull first»).** At launch and at every return to the foreground, after the sync, `GET /v1/note-reminders` (all of the person's) is compared with the
  phone's pending notifications: one that vanished on the server (it fired, or was deleted on the web or on Android) is cancelled here; a new future one (set on the
  web or Android) is scheduled here with the note title the server stored; `l-…` ones are left alone; never more than 60 pending (iOS keeps 64). Offline: nothing happens.
- **Tap.** A tap on the notification (also while the app is open: the banner is shown in the foreground) opens its note: the key is `r:<server note id>` or
  `l:<local id>`, looked up for a few seconds in case the sync has not brought the note yet. A tap that cold-launches the app can be missed if iOS delivers it before the
  Kotlin side has installed the delegate (it is installed when the first screen is created); if that shows up on a phone, the delegate moves to the Swift `App` init.
- **Seams.** `ReminderScheduler` (platform: iOS `IosReminderScheduler`), `NotesRemote.noteReminders/addNoteReminder/deleteNoteReminder` (default: unsupported;
  `ApiNotesRemote` via the new `BrainRepository.personPrefsFor(profileId)`: the profile that owns the notes, never the active one), `NotesEnv.reminders` and
  `NotesEnv.openRequests` (each tap delivered once). No Swift file, no entitlement, no Info.plist key.
- Debug launch argument: `-eriDevRemind YES` (with `-eriDevFixture YES -eriDevOpen "Weekend trip"`) opens the dialog; the fixture server keeps reminders in memory.
- **Not done / needs the paid account.** A reminder is shown only by the phone that set it or that reconciled it while the app was open: a server-side reminder
  set on the web is shown on iOS only after the app has been opened once after setting it (no APNs to wake the app); on Android the server's push does it. Delivery
  with the app closed for days on a reminder created elsewhere needs APNs (paid account). A free-account build also expires after 7 days.

### 410.2 Tests and what is verified

- `NoteRemindersTest` (commonTest, 14 tests): presets (morning, too late for the evening, over the end of the month and the October clock change), parsing,
  reconcile (cancel vanished, schedule new, leave `l-` alone, 60 limit), the orchestration with a fake phone and a fake server (online, offline, server down,
  notifications refused, cancelling server and local reminders, a 404, listing by server or local id, reconcile quiet offline) and the tap lookup.
- JVM: `:core:notes:testDebugUnitTest`, `:core:network:testDebugUnitTest`, `:app-notes:testDebugUnitTest`; `compileKotlinIosSimulatorArm64` of `:core:notes` and `:app-ios-note`
  (the `UserNotifications` binding compiles).

### 410.3 Mac checklist (ERI Note, a real phone for the notification itself)

1. Open a note, ⋮ → Remind me → «In an hour» (iOS asks for notification permission the first time: allow). The dialog says «Set. It is on this phone and on the server.»,
   and the reminder appears under «Already set». Lock the phone: the notification arrives at the time with the title «Reminder» and the note title; tap it: the note opens.
2. Same with the app in the foreground: the banner is shown; tap opens the note.
3. Airplane mode: set one: the dialog says «this phone only». Cancel it: works. Set one online, go offline, cancel: the dialog asks you to connect.
4. Refuse notifications (iOS Settings → ERI Note → Notifications off): setting a reminder says it is saved but notifications are off.
5. Set a reminder for the same note on the web or Android, open ERI Note: it is scheduled here (check the list in the dialog); delete it on the web, return to the app: it disappears here.
6. Italian: «Ricordamelo», «Tra un’ora», «Stasera alle 18:00», «Domani alle 9:00», «Scegli data e ora…».
