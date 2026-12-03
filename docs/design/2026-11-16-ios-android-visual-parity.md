# iOS vs Android visual parity (2026-11-16)

Goal: before the iOS apps go on a real iPhone, compare them with the Android apps **side by side, on the same screens, with the same
data and the same logical size**. There is no Android device here, so the Android references are rendered **on the server, on the JVM**,
from the real Compose screens of the four Android apps. The iOS side is the simulator, driven with the apps' debug launch arguments.
Everything shown is invented fixture data.

## How the images are made

| | Android (reference) | iOS |
|---|---|---|
| Tool | Roborazzi 1.79.0 (Apache-2.0) + Robolectric 4.16.1 native graphics (MIT), test scope only, nothing in the APKs | `xcrun simctl io screenshot` |
| Size | 402 x 874 dp at 3x (1206 x 2622 px) = the iPhone 17 Pro simulator; committed at 50% (603 x 1311) | 1206 x 2622, committed at 50%, 256-colour PNG |
| Variants | light/dark x en/it, `<state>-<theme>-<lang>.png` | same |
| Data | Chat: the shared `FixtureChatBackend` (same answer text). Task / Note: mirrors of the iOS fixtures (`TaskFixture`, `FixtureNotesRemote` live in iOS-only modules, so they are copied into the tests: keep them in step). Brain: the iOS fixture backend and the local fake server for Today | `-eriDevFixture` |
| Screens | the real composables of each app: `TaskListScreen`, `QuickAddBar`, `TaskSheet`; `NoteListScreen`, `NotesDrawer`, `NoteEditorContent`, `SettingsContent`; `ConversationPane`, `HistoryPane`; Brain's real `HomeScreen` (bottom bar and orb included) | the shared `:core:*` screens |

Files: `docs/design/assets/parity/android/<app>/` and `.../ios/<app>/` (`chat`, `tasks`, `notes`, `brain`), about 8.5 MB in all.

### Regenerate the Android images

The tests live in `apps/brain-android/<app>/src/testDebug/**/parity/` and are **excluded from every normal test run** (they only run with the
lifecycle task below, so CI cost is unchanged). One Gradle at a time, as `docs/dev/android.md` says; on the server, in the throwaway container
with the host lock:

```bash
cd apps/brain-android
./gradlew recordParityShots -Pparity.out=/abs/out/dir          # the four apps (~3 min warm)
./gradlew :app-tasks:recordParityShots -Pparity.out=...        # one app
```

On GitHub: run the `android-parity-shots` workflow (workflow_dispatch only); the PNGs are the `android-parity-shots` artifact.

Roborazzi's Gradle plugin was **not tried** (its AGP 9.4 compatibility is unknown and the plugins must be declared once at the root): the plain
library does the same job (`captureRoboImage`, record mode switched on by one system property) and works with Kotlin 2.4 / AGP 9.4.1 / Compose
BOM 2025.12. Paparazzi was not evaluated: Robolectric was already a dependency of the project and the apps' real `Application` (Brain, Chat)
runs under it.

### Regenerate the iOS images

On the Mac, apps already built, simulators booted. Per shot: `xcrun simctl ui <udid> appearance light|dark`, then
`xcrun simctl launch <udid> <bundle> -AppleLanguages "(it)" -AppleLocale it_IT -eriDevFixture YES [-eriDevOpenChat fx-long | -eriDevNewChat YES |
-eriDevView upcoming|inbox|completed | -eriDevDraft "buy milk tomorrow" | -eriDevOpen "Call the dentist" | -eriDevDrawer YES | -eriDevPreview YES |
-eriDevScreen settings|trash | -eriDevTab today|agenda|memories|more|notifications]`, wait, `xcrun simctl io <udid> screenshot`.
Clean status bar: `xcrun simctl status_bar <udid> override --time 9:41 ...`. ERI Note keeps its in-app theme and text size between launches:
reset them with `xcrun simctl spawn <udid> defaults write <bundle> notes_theme SYSTEM` (and `notes_text_size NORMAL`) or every shot comes out dark and large.
ERI Brain's Today needs the small local fake server of the QA kit (`-eriDevServer http://127.0.0.1:<port> -eriDevToken x`).

### Honest limits

* Robolectric draws **no status bar, no navigation bar, no safe area**: compare from the top of the content, not the pixels at the edge.
* The Android shots are the **app's own state-less screens** with fixture state, not the full app on a device: no gestures, no IME, no animation (the clock is frozen).
* Android ERI Brain shows a "notifications off" banner (a real state of an app with no push permission) that pushes the content down 96 px.
* Android ERI Brain has **Italian-only strings in code** (see B1): its "en" images show Italian labels.
* Not compared: Android ERI Note's **trash** (its screen needs a ViewModel; the iOS shots exist), Brain's **Diario/Journal** and its **ERI chat tab** (no preview hook on Android), the **settings** screens of Brain on both sides, the orb long-press, the software keyboard, and the Mac QA's top finding (words broken mid-word in Brain's embedded chat table: this run did not open Brain's chat; Android's chat tables, which share the same markdown, do not break words).
* Compared in light English first. Dark and Italian were only spot-checked (rows say which images were opened); all the images are committed so the rest can be looked at. Pixel diffs were not used: the judgement is visual.
* The iOS builds on the Mac are the ones built before this session; two differences below may already be fixed on main (marked "check on next build").

Severity: **S** cosmetic, **M** visible, **L** structure or behaviour. Owners: Chat = `:core:chatui` / `:core:onboarding`, Task = `:core:tasks`, Note = `:core:notes`, Brain = `:core:brainshell` / `:core:today`, DS = `:core:designsystem` (shared, fixed here when small).

## ERI Chat

| State | Images | Differences seen | Sev | Proposed fix | Owner |
|---|---|---|---|---|---|
| Conversation list | [A](assets/parity/android/chat/list-light-en.webp) / [iOS](assets/parity/ios/chat/list-light-en.webp) | Android: a **drawer** (feature tiles Projects/Code/Artifacts/Scheduled/Studio, filter chips All/Chat/Voice/Code, "Recent" rows with a category line, a "New chat" button, a help button). iOS: a **full list screen**: large "ERI Chat" title, round "+" button, search field, rows with title, relative time and a two-line preview. | L | Product decision, not a bug: the iOS list has no tiles, no filters, no projects, no Code/Studio. Decide whether iOS needs the tiles/filters or stays a simple list. | Chat |
| Long conversation (table, code, checklist) | [A](assets/parity/android/chat/conversation-light-en.webp) / [iOS](assets/parity/ios/chat/conversation-light-en.webp) | Markdown is **identical**: headings, bullets, numbered badges, both tables, quote, inline code, same clipping of the wide table at the right edge (no scroll hint on either). Header differs: Android has a hamburger, agent selector "ERI" with the chat title under it and an overflow menu; iOS has a round back arrow, the title and the orb. Action row under the answer: Android copy / read aloud / share / regenerate, iOS only copy. | M | Add read-aloud, share, regenerate to iOS answers (or accept). Table clip hint is shared: add a fade or scroll cue on both. | Chat |
| Composer / new chat | [A](assets/parity/android/chat/new-chat-light-en.webp) / [iOS](assets/parity/ios/chat/new-chat-light-en.webp) | Android: a large card with a field and a row of "+", "Deep Search", model pill "Auto" with a local badge, mic, orb; time-of-day greeting "Good afternoon", subtitle, three starter chips. iOS: a slim pill field with a round send arrow, heading "How can I help?" under the orb, no starters. | M | Starter chips and the model/mode row are Android-only features: decide per feature whether iOS gets them. Greeting copy differs ("Good afternoon / Ask ERI anything" vs "How can I help?"). | Chat |
| Dark | [A](assets/parity/android/chat/conversation-dark-en.webp) / [iOS](assets/parity/ios/chat/conversation-dark-en.webp) | Inspected: same structure as light, contrast fine on both (tables, quote, inline code, composer). Italian: not inspected. | - | - | - |

## ERI Task

| State | Images | Differences seen | Sev | Proposed fix | Owner |
|---|---|---|---|---|---|
| Today | [A](assets/parity/android/tasks/today-light-en.webp) / [iOS](assets/parity/ios/tasks/today-light-en.webp) | Same data (the "1 of 5 done" counter agrees on both). Android: hamburger menu (drawer), big title, long date, **gradient progress bar**, **"Today's plan" card with a "Plan the day" button**, groups drawn as **white cards** with list dot + due. iOS: no menu, title + short date ("Mon 16 Nov"), a plain thin progress bar, **list chips row** (Today 5 / Upcoming 3 / Inbox 3 / Home 4 / Studio, the last one clipped with no fade), flat rows without cards, "Today" repeated as sub-line on every row, priority shown as coloured circle (Android: only overdue red). Add bar: Android has the orb button; iOS a grey send arrow. | M | Card grouping and the plan card are the main visual gap; the chips-instead-of-drawer is a navigation decision (L if both must match). Add a fade to the clipped chip row. | Task |
| Upcoming | [A](assets/parity/android/tasks/upcoming-light-en.webp) / [iOS](assets/parity/ios/tasks/upcoming-light-en.webp) | Android groups by "Tomorrow / Wednesday 18 / Saturday 21" in cards with list dot, time and `#health`. iOS groups by "Tue 17 Nov" headers, flat rows, repeats the date under every title, no list dot, no labels, coloured priority circle on one row. | M | Same cards/dots/labels gap as Today. | Task |
| Inbox / Done | [A](assets/parity/android/tasks/inbox-light-en.webp) / [iOS](assets/parity/ios/tasks/inbox-light-en.webp) · [A](assets/parity/android/tasks/done-light-en.webp) / [iOS](assets/parity/ios/tasks/done-light-en.webp) | Android "Completed" (card, list dots); iOS "Done" (flat, no list dot, and its subtitle says "0 tasks" while two are listed: real counting bug). Chip/menu difference as above. Copy differs: "Completed" (Android) vs "Done" (iOS); the iOS Italian chip row shows both "In arrivo" and "Inbox". | S-M | Align the copy (Completed or Done); fix the iOS "0 tasks". | Task |
| Quick add | [A](assets/parity/android/tasks/quick-add-light-en.webp) / [iOS](assets/parity/ios/tasks/quick-add-light-en.webp) | Nearly identical: same parsed chips (date, list) above the typed text, same black send circle. Android card is slightly taller/rounder. | S | - | Task |
| Task editor | [A](assets/parity/android/tasks/editor-light-en.webp) / [iOS](assets/parity/ios/tasks/editor-light-en.webp) | **Different pattern**: Android opens a **bottom sheet** over the list (title, date / time / list chips, "Add a step", snooze, "Break into steps" with ERI). iOS opens a **full page** (Title, Notes, Due chips, time chips, Repeat, Reminder, Priority, trash). iOS is the more complete editor (repeat, reminder, priority, notes, delete); Android's full editor is a separate screen not rendered here. | L | Decide: sheet-first like Android or full page first; add "Break into steps" (ERI) to iOS if it should match. | Task |
| Dark / Italian | e.g. [A](assets/parity/android/tasks/today-dark-it.webp) / [iOS](assets/parity/ios/tasks/today-dark-it.webp) | Contrast fine on both. Fixture titles stay English (expected); labels Italian on both ("In ritardo" vs "Scaduti", "gg fa" vs "g di ritardo"). | S | Unify the overdue wording. | Task |

## ERI Note

| State | Images | Differences seen | Sev | Proposed fix | Owner |
|---|---|---|---|---|---|
| List | [A](assets/parity/android/notes/list-light-en.webp) / [iOS](assets/parity/ios/notes/list-light-en.webp) | Same data, same cards, same chips (folder, 1/4 checklist, Conflict badge, star), same section overlines (This week / November / October), same "New note" floating button. The only visible difference: Android shows a settings gear at the top right (iOS reaches settings only through the drawer). The iOS title sits lower because of the status-bar inset; "5 days ago" vs "4 days ago" is the two runs having different clocks, not a bug. | S | Add the gear on iOS or keep drawer-only. | Note |
| Drawer | [A](assets/parity/android/notes/drawer-light-en.webp) / [iOS](assets/parity/ios/notes/drawer-light-en.webp) | Identical structure: All notes / Favorites / folders with counts / Trash / New folder / Settings with sync dot. Android adds the orb next to "ERI Note". | S | - | Note |
| Editor | [A](assets/parity/android/notes/editor-light-en.webp) / [iOS](assets/parity/ios/notes/editor-light-en.webp) | Same header (back, star, share, overflow), folder chip, "Synced", title, `##` marker kept on the heading line, checklist. **Toolbar**: Android is a full-width card with B, T, list, check, **image, drawing, mic and the orb**; iOS is a small centred pill with B, T, list, check only. Android keeps the `##` heading in the body weight, iOS too. | M | Image / drawing / mic / orb are Android-only features; the pill is the intended iOS shape (decide per feature). | Note |
| Preview | [A](assets/parity/android/notes/preview-light-en.webp) / [iOS](assets/parity/ios/notes/preview-light-en.webp) | **Bug (dark, iOS): the heading "Packing" is drawn near-black on the dark background** (also found by the Mac QA). Cause: `MarkdownText` text had no content colour and the iOS app has no Material `Surface` above it (the same thing happened in my Android harness until I wrapped it in a `Surface` like the real activities do, which is how the cause was found). **Fixed here** in `:core:designsystem` (`LocalContentColor` set from the palette); the real Android app is not affected (its activity has a `Surface`). Other difference: Android's preview shows an empty composer card with the orb at the bottom. | M (fixed) | Verify on the next iOS build. | DS (done) |
| Settings | [A](assets/parity/android/notes/settings-light-en.webp) / [iOS](assets/parity/ios/notes/settings-light-en.webp) | Android: Sync, Theme ("Follows the system"), Text size, **ERI toggle** ("Can read a note to answer you"). iOS: Sync, Theme with an inline System/Light/Dark segmented control, Text size; **no ERI toggle**. | M | Add the ERI toggle to iOS settings if the feature exists there. | Note |
| Trash | (iOS only: [iOS](assets/parity/ios/notes/trash-light-en.webp)) | Not rendered on Android (screen needs its ViewModel). | - | Render it next time. | - |
| Dark / Italian | [A](assets/parity/android/notes/preview-dark-it.webp) / [iOS](assets/parity/ios/notes/preview-dark-it.webp) | Only the preview was inspected (dark, Italian): same layout; the "Packing" heading is invisible on iOS only (the bug fixed here, see Preview). The other Note states in dark / Italian were not inspected. | - | - | - |

## ERI Brain

| State | Images | Differences seen | Sev | Proposed fix | Owner |
|---|---|---|---|---|---|
| B1 Language | all `*-en.png` | **Android ERI Brain is Italian-only in code** ("Oggi", "Agenda", "Memorie", "Altro", "Il tuo Brain", "Cosa so di te su...", the section names): an English phone still sees Italian. iOS has proper EN and IT. | L | Move Android's labels to string resources with EN defaults. | Brain (androidApp) |
| Today | [A](assets/parity/android/brain/today-light-en.webp) / [iOS](assets/parity/ios/brain/today-light-en.webp) | Android: soft gradient header glow, bell without a badge, greeting + name, four info chips (weather, events, tasks, overdue), then **cards: Agenda, Task (grouped Overdue / No due date), Weather (large temperature), Diary**. iOS: no gradient, bell **with a badge (3)**, greeting + chips, then **"Morning brief" card, Agenda card, "To do today" card with square checkboxes**. Behaviour difference on the same data: iOS counts only the events **still to come** ("0 events left", "Nothing left on the calendar today": Team sync at 10:00 had passed when the shot was taken), Android lists and counts all of today's events ("1 event today"). | M | Align the card set (weather and diary cards are Android-only, "Morning brief" is iOS-only) and decide whether Today shows the whole day or what is left. | Brain |
| Agenda | [A](assets/parity/android/brain/agenda-light-en.webp) / [iOS](assets/parity/ios/brain/agenda-light-en.webp) | Android: Day / Week / Month switch, search and prev/next/Today buttons, a week strip with day numbers and dots, the day's events with start/end times. iOS: a plain **list of upcoming days in cards** with "All day" and location, no view switch. | L | iOS has no Week/Month views or day strip. | Brain |
| Memories | [A](assets/parity/android/brain/memories-light-en.webp) / [iOS](assets/parity/ios/brain/memories-light-en.webp) | Android: count subtitle, search, rows with the date and a source line ("fonte sconosciuta" is a fixture artefact), a floating "Ricorda" (add) button. iOS: search and rows with a dot and a date, no add button. | M | Add the "remember" action on iOS if wanted. | Brain |
| More grid | [A](assets/parity/android/brain/more-light-en.webp) / [iOS](assets/parity/ios/brain/more-light-en.webp) | Android: **many sections** in 2-column cards under "Oggi / Conoscenza" (Notifications, Health, Finance, Tasks, Diary, News, Contacts, Graph...). iOS: only **3** (Notifications with a badge, Journal, Settings) under "Today / System"; settings is a card here, on Android it lives in the profile sheet. | L | Expected: iOS ships a subset. Track which sections get ported. | Brain |
| Notifications | [A](assets/parity/android/brain/notifications-light-en.webp) / [iOS](assets/parity/ios/brain/notifications-light-en.webp) | Android: filter chips (All / Unread / Brief / Reminders / Alarms), cards with an icon, time, a read dot and a category pill, "Mark all read" button. iOS: simple rows with a coloured dot, "Mark all read" as text link, no filters, no icons or pills. | M | Add icon + category pill and filter chips to iOS. | Brain |
| Bottom bar / orb | every Brain shot | Both: five slots, orb in the centre with its "ERI" label, same icons. iOS draws the orb slightly higher and the bar lighter; badge "3" on More (iOS only). | S | - | Brain |
| Dark / Italian | e.g. [A](assets/parity/android/brain/today-dark-it.webp) / [iOS](assets/parity/ios/brain/today-dark-it.webp) | Contrast fine. Italian: iOS fully translated ("0 eventi ancora"); on Android EN and IT are the same. | - | - | - |

## Fixed in this change

* **`:core:designsystem` `MarkdownText`**: content colour now taken from the palette. Cured near-invisible headings and paragraphs in iOS Note's dark Preview (reproduced in the Android harness before wrapping it in a `Surface`, then fixed). Needs a new iOS build to be seen on the Mac.
* Android harness: `BrainApplication` made `open` (WorkManager has to be initialised before `onCreate` in Robolectric).

## Left for the owners

Everything in the tables marked with an owner other than DS: the main items are Task cards and plan card (M), Task editor pattern (L), Note settings ERI toggle and editor toolbar (M), Brain agenda views, More grid and notification filters (L/M), Brain Android i18n (L), Chat list vs drawer and composer (L/M).
