## 472. ERI Brain on iOS: News, Agenda reminders and the voice Diario entry (2026-11-24, branch `feat/ios-brain-news-agenda`)

Gap 7 of the parity audit (`_plans/ios-android-parity-20261124.md`): three things Android's ERI Brain has and the iOS one lacked. None needs the
paid Apple account.

### 472.1 News («Altro» → Notizie)

Read only. `GET /v1/news/items` (the server's ranked stories, the same API as Android; `SectionsApi.newsItems` already existed in
`:core:network`) shown as rows with section · publisher · the one-line «why», a row of sections to filter by (the person's priority sections
first), pull to refresh. A tap opens the article in the browser (`https`/`http` only; the story's address, else its first source's) and tells
the server it was read (`feedback read`). A server that is not linked or has News off answers with its error, shown by the usual error state.
`brain://news` now opens it (it used to fall back to Oggi).

(Images, thumbs feedback and the newsletter card were added in §501.) Not ported from Android's 856-line screen: images (`/v1/news/image/{id}`), thumbs up/down/less feedback, subtopics, the newsletter card and
the widget. Sources, sections and the newsletter are edited on the web (owner rule: settings on the web).

### 472.2 Agenda reminders

Local notifications for the events of the server's calendars (what the Agenda tab shows): 15 minutes before a timed event, at 08:00 for an
all-day one; the next 14 days, at most 30 (iOS keeps 64 pending per app). Off until the person turns it on (Settings → «Agenda reminders»,
this phone only: it is a notification permission, not a server setting). When on, every time the app comes to the front the calendar is read
again and all `agenda:*` notifications are replaced; offline keeps the ones already scheduled.
Same limit as ERI Task's reminders (SPEC 401): an event changed on another device is picked up at the next open. Real push is the APNs work.

The code uses `UNUserNotificationCenter` and never sets its delegate (another feature owns that): a reminder firing while the app is open
is not shown as a banner. `AgendaReminderPlan` (pure, `AgendaReminderPlanTest`), `AgendaReminders` (state, permission), `IosAgendaReminders`.

### 472.3 Voice Diario entry

A mic button next to «Save» in Diario: first tap records (16 kHz mono WAV, microphone permission asked then), second tap sends it to
`POST /v1/app/journal/audio` (the server's STT transcribes it, files it verbatim and distils the facts: the same endpoint as Android's
`add_journal_audio`). The phone recognises nothing and no audio goes to a recogniser ERI does not own (SPEC 445). Errors: microphone off,
nothing recorded, offline/timeout/server (the usual sentences). `JournalRecorder` (interface), `IosJournalRecorder` (the recipe of ERI Note's
dictation), `JournalWriter.toggleVoice` (`JournalWriterTest`). `NSMicrophoneUsageDescription` of ERI Brain now mentions the diary.

### 472.4 Not verified

No Mac: the Swift-free but Kotlin/Native parts (`IosAgendaReminders`, `IosJournalRecorder`) are compiled only by the iOS CI; none of the
three was run on a simulator or device. Not exercised: a real notification firing, microphone permission flow, a recording the server
accepts, News against a linked server (the fixture backend has no news).
