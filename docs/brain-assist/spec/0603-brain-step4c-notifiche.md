## 603. ERI Brain for Android: Notifiche moves to `:core:brainshell` (2026-11-26, branch `refactor/brain-step4c-notifiche`)

Step 4, part C, of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 520, 550-552, 562, 601 and 602. Same method: the shared side grows to the superset of what Android does, Android draws the shared screen, the Android copy goes. iOS's light `NotificationsSection` (a list with a filter, no delete, no approvals, no «load older», no offline copy) is gone; both apps draw one `NotificationsScreen`.

### 603.1 What moved
- **Screen** (`:core:brainshell` `sections/NotificationsScreen.kt`): Android's layout verbatim: header with the unread line and «Mark read», the filter chips (Unread and the six categories, filtered by the server), the card of the requests waiting for an answer with its countdown, the offline banner, the day groups (Today / Yesterday / long date, with the year when it is not this one), swipe to delete, the cards with the icon tile, the `Tag`s, «Show all» / «Collapse» and «Load older», pull to refresh, and scrolling to the notification a tap from the drawer opened (`SectionNav`).
- **Controller** (`NotificationsController.kt`): Android's `NotificationsViewModel` without the `ViewModel`: `start`, `reset`, `reload`, `loadMore`, `setFilter`, `markRead`, `markAllRead`, `delete`, `focus`, `refreshApprovals`, `preview`; one `StateFlow<InboxUi>`; the scope is the host's. The first unfiltered page is kept per profile (`InboxCache`) and shown first, and stays on screen with the offline banner when the server does not answer.
- **`InboxState`**: the unread counter and the «a notification arrived» signal that Android's `Inbox` object held. `Inbox` keeps its API and delegates to one `InboxState`; `SectionLoaders` has its own for iOS. The controller reads and moves the counter through it, so the badges follow.
- **`InboxBackend`** (new port): `page(unreadOnly, category, before)`, `unread`, `approvals`, `markRead`, `markAllRead`, `delete`. `ApiInboxBackend` is the real one (Android builds it over `repo.api()`; iOS gets it from `RepositorySectionsBackend.inboxPort`, without approvals); `SectionsInboxBackend` reads a plain `SectionsBackend` (dev fixture, fakes: filters applied locally, nothing deleted on a server).
- **Slots for what is the platform's**: `onOpenLink(notification, link): Boolean` (Android: ERI Chat hand-off for a conversation, the system for the other links; iOS: the shell's router; false = «it could not», and the full text opens in place), `onOpenApproval` (Android: the approval screen; null on iOS, where the requests are neither asked for nor listed), `refreshOnOpen` (iOS reloads each time the section opens; Android's view model outlives it).
- **`androidApp`**: `NotificationsScreen.kt` goes from 576 to 70 lines: the view model (same name, constructor and `preview` signature, now with optional approvals / offline / next page / expanded: the design gallery and the parity test use it) and the two intents.
- **iOS**: `BrainShell` draws the shared screen; `NotificationsSection`, `InboxFilter` and `SectionLoaders.markRead / markAllRead` are gone (the controller does them).
- **Strings**: the ten Android-only keys (`notif_cat_*`, `notif_all_marked`, `notif_yesterday`, `action_collapse`, `action_show_all`) moved with `move_strings_to_shared.py --also`; `notif_unavailable` and `nav_today` are gone (nothing reads them), and so are the iOS keys the old section used (`nt_*`, `sec_mark_all_read`, `sec_notifications_empty`).

### 603.2 Choices
- **Android's wording wins** where the two sections said the same thing differently («Briefing» not «Brief», «Alerts» not «Alarms», «Show all» / «Collapse»).
- **The filter is the server's**, as on Android (`unread=` and `category=`), not a local `keeps()` over the loaded page: a category that is older than the first page is still found.
- **Failures read like the other sections** (602.3): the short sentence of the kind of failure, in a toast for an action, and «Could not load» with «Try again» for the list.

### 603.3 Differences, on purpose
1. **Failures read like the other sections** (602.3 point 2): the title («Could not load» / «Sign in again») and the short sentence of the kind of failure, a «Try again» button in the language of the app; the old «Notifications unavailable» and the raw server message are gone. A failed action (delete, mark all read, load older) says the same sentence in the toast instead of the server's text.
2. **The list load has the UI timeout** every other section has: a request that hangs ends in the «timed out» sentence (or in the offline banner, when there are rows on screen) instead of spinning for ever.
3. **The day headers follow the app language** through the resources (weekday and month names, as the Agenda does); they followed the device locale. Same in the common case.
4. **An empty or blank link opens the text in place** (Android sent a blank link to the system).
5. iOS gains, and Android does not change: the Android layout (header with the unread line, the chips with the server's filter, the day groups, the cards, swipe to delete, «Load older», pull to refresh, the offline banner with the copy on the phone), «Show all» / «Collapse», and Android's wording («Briefing», «Alerts»). iOS still has no screen to answer an approval: the requests are not listed there.

### 603.4 Not moved
- `Inbox` (the app-wide counter, the push hook, `markReadFromNotification`) stays in `androidApp`: it is Android's plumbing; only its state moved (`InboxState`). `InboxPrefsStorage` (the preferences of the copy on the phone) too.
- `NotificationsCard` (`ui/notifications/`, the card of Oggi), `Notifier` and the push service are not part of this step.
- `SectionsCommon.kt` still has the layout pieces for the sections that did not move (602.4); `Tag`, `ChipRow`, `EmptyHint` and `LoadBox` lose one more user.

### 603.5 Checked
- Docker `eclipse-temurin:17`: `:core:brainshell:testDebugUnitTest` (new `NotificationsControllerTest`: the server's filters and «load older» without duplicates, an optimistic read counted once with the server's counter winning, delete and its rollback with the sentence, mark all, offline rows, the copy on the phone, approvals and their failure, a push reloading, `focus`, `reset` and `preview`; `SectionLoadersTest` moved to the controller), `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`, `:core:brainshell:lintDebug`.
- `:androidApp:recordParityShots` on the commit before the move (`955e9bd0`, which only adds the preview arguments and the six states, on fixed hours of the day so two runs draw the same clock) and on this branch: 152 PNG (Today, Agenda, Memorie, Altro, the ten shots of 602, and Notifiche in six states: the usual list, with a request to approve, empty, offline, with «Load older», and with an expanded and an undelivered card; light / dark, en / it). **All 152 are byte-identical**: Android does not change by a pixel.
- iOS klibs on Linux, no errors: see the list below.
- `scripts/spec-sections.py`.

### 603.6 Not checked
- No emulator: swipe to delete (the gesture itself), the pull to refresh, opening a link in ERI Chat or the system, the «no app» fall-back to the text in place, the approval screen from the card, scrolling to a notification opened from the drawer, a push arriving while the section is open, the copy on the phone with the server really down. The parity shots draw states, not gestures.
- iOS: the klibs compile on this host; not linked, not run, no simulator: the screen on an iPhone (swipe, pull to refresh, the header), the reload on every opening, a link opened through the router.
