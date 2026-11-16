# ERI Task: iOS parity audit (2026-11-16)

Goal: ERI Task on iOS should look and behave as close as possible to the Android app before the first real-iPhone test.
Android is the reference (`apps/brain-android/app-tasks`, ~5,000 lines of UI), iOS is `:core:tasks` (shared engine + one
481-line `TasksApp.kt`) hosted by `:app-ios-task` and `apps/brain-ios/ERITask/`. Verified with the simulator fixture
(`-eriDevFixture YES`, invented data, added in this work); what was seen is described in the PRs (no screenshots are committed).

## Riepilogo (italiano)

L'engine (store, sync, merge, ricorrenze, viste Oggi/Prossimi/Inbox/Fatti, liste) è già condiviso e identico. Il divario è
tutto nella **UI**: Android ha cassetto, ricerca, barra di aggiunta rapida con linguaggio naturale e chip di anteprima,
pannello dettaglio, editor completo (promemoria, etichette, ripetizione, assegnatario), Spesa, liste condivise, Lavoro,
Impostazioni, widget. Su iOS c'è l'elenco con chip di vista, una barra di aggiunta semplice e un editor minimo. Ordine di
lavoro: (1) parser del linguaggio naturale in codice comune + chip di anteprima; (2) ricerca e righe/intestazioni come
Android; (3) editor: etichette, ripetizione, promemoria, selettore data; (4) Impostazioni e gestione liste; (5) onboarding
condiviso quando atterra `:core:onboarding`. Non possibile su iOS: widget Glance, allarmi esatti, push UnifiedPush
(vedi `2026-11-15-ios-push-and-background-sync.md`).

## Gap table

Effort S/M/L. «Common» = doable in Compose Multiplatform in `:core:tasks`; «Swift» = needs SwiftUI/iOS APIs; «N/A» = not possible on iOS.

| # | Feature | Android (file) | iOS now | Effort | How |
|---|---------|----------------|---------|--------|-----|
| 1 | **Natural-language quick add** («pagare bolletta venerdì alle 18 #casa !alta ogni mese»), it+en, offline | `domain/QuickAddParser.kt` (265 lines, `java.time`, `Normalizer`), tests `QuickAddParserTest` | none: the bar adds the raw text | M | DONE (PR 1): `NaturalQuickAdd` in `:core:tasks`; the Android `QuickAddParser` is now an adapter over it, same tests, plus the cases run on the iOS simulator |
| 2 | Quick-add bar: live parse chips (date, time, list, priority, labels, repeat, reminder), round send button, shadow card over a fade | `ui/QuickAdd.kt` | flat bar with an «Add» button | M | Common |
| 3 | Quick add applies priority, repeat, labels, reminder, due time, target `#list` | `TasksViewModel.submitQuick` | only the due of Today | S | Common (`TaskOps.addParsed`) |
| 4 | Search across all views | `TaskScreens` search bar, `TaskView.Search` | none | S | Common |
| 5 | Header: title + subtitle («Tuesday 14 November · 2 of 6 done», «N tasks · shared with…») + progress bar on Today | `TasksHome.viewSubtitle`, `TaskScreens` | title + sync line | S | Common |
| 6 | Drawer: smart views (Inbox, Today, Upcoming, Overdue, Done, Assigned), lists with counts and colour dots, labels, Shopping, Work, Settings, sync dot | `TasksHome.TasksDrawer`, `ListAccent` | scrolling chips | M | Common (modal side sheet; chips stay as a quick row) |
| 7 | Task rows: priority-ringed circle, due chip with overdue rose, subtask count, repeat icon, list dot in smart views, swipe to snooze/done, drag to reorder | `ui/TaskRows.kt` | circle, title, due, subtasks count | M | Common (swipe: `SwipeToDismissBox` is Material3-common; drag: later) |
| 8 | Undo snackbar after delete / add confirmation | `TasksHome` snackbar | none | S | Common |
| 9 | Task detail sheet (tap on a row) then full editor | `ui/TaskSheet.kt` | straight to the editor | M | Common |
| 10 | Editor: labels, repeat picker (daily/weekly/yearly/none + custom), reminders (at due, N min before), assignee on shared lists, ERI help («break into steps», «schedule», «plan») | `ui/TaskEditor.kt` (440 lines) | title, notes, due chips (±1 day), priority, list, subtasks | L | Common; ERI help needs `:core:network` assistant call |
| 11 | Due-date picker with time | editor `DatePickerDialog` + time | chips ±1 day, no time | M | Common (`DatePicker`/`TimePicker` Material3 are common) |
| 12 | Settings: sync (last sync, pending, now), lists (rename, share, notify), notifications, reminders permission, account section, work toggle | `ui/SettingsScreen.kt` (340) | none | M | Common + account part from the shared module |
| 13 | List management: new / rename / delete list with confirmation, shared list creation and members | `ListDialogs.kt`, `SharedLists.kt` | none (lists come from the server) | M | Common (needs online API calls in `TasksApi`: present) |
| 14 | Shared household lists (members, assignee initials, «added by / completed by», «from another app») | `SharedLists.kt`, editor | data model present, no UI | M | Common |
| 15 | Shopping list (Mealie), badge in drawer | `ShoppingScreen/ViewModel` (Shopping.kt in common) | none | M | Common; only for people with Mealie |
| 16 | Work list «assigned to me» | `WorkListScreen.kt` (`WorkTasks` in common) | none | S | Common |
| 17 | «Plan of the day» card and «Break into steps» (ERI) | `PlanCard.kt`, `AskEri.kt` | none | M | Common |
| 18 | Empty states with illustration/copy per view | `TaskScreens` | one grey line | S | Common |
| 19 | Voice dictation into the bar (ERI orb) | `QuickAdd` + `RecognizerIntent` | none | M | Swift (SFSpeechRecognizer) or the shared voice module; later |
| 20 | Onboarding / first run | shared `:core:onboarding` | DONE (PR 3): the shared screen (token, QR, sign-in); first render takes ~30 s on a cold simulator (Metal shader compile); expected faster on a device, unverified | S | Common; rebase on the Chat agent's `:core:onboarding` PR when it lands (the screen is Italian-only until then) |
| 21 | ERI Orb v2 on the voice button | `:core:designsystem` (Brain agent) | n/a | S | Rebase on their PR |
| 22 | Reminders as notifications | `reminders/Reminders.kt` (AlarmManager, exact alarms) | none | M | iosMain Kotlin (`platform.UserNotifications`, no Swift needed): local notifications scheduled from the synced due times (pull-first design, push design doc): up to 64 pending, rescheduled on every sync/foreground; the permission prompt needs a tap |
| 23 | Widget «Today» | `widget/TodayTasksWidget.kt` (Glance) | none | L | Swift: WidgetKit later (needs an App Group to share the store: needs a signed team; not on the free account) |
| 24 | Push (shared-list changes) | `push/*` UnifiedPush | none | N/A now | free Apple account has no APNs; foreground refresh only |
| 25 | Tablet split view (≥720 dp) | `TasksHome` wide mode | single column | S | Common, later |

Already equal: views and counts logic, board grouping, recurrence advance on done, subtask tree, offline-first store,
three-way merge sync, en/it strings for the basics, Geist font and theme, dark mode, safe areas.

## Order of work

1. Parser + chips + applying all fields (rows 1-3), search (4), header (5), empty states (18).
2. Drawer (6), rows polish (7), undo (8), detail sheet (9).
3. Editor (10-11), settings and lists (12-13), work (16).
4. Onboarding (20) and orb (21) after their PRs; reminders (22) as a Swift follow-up.

## Still different after steps 1-3 (seen on the simulator)

No drawer (lists are chips), no list colour dots, no ERI orb on the quick-add bar (voice not wired; orb v2 pending), subtasks are
shown flat in Today (the board nests them only in list views), the Today subtitle uses the short date («Mon 16 Nov») where
Android writes the full one, no swipe/drag, no undo snackbar, no detail sheet, no settings, shared lists, shopping, work, plan card.
