# ERI Task: iOS parity audit (2026-11-16)

Status: **audit, point in time (2026-11-16)**. The iOS ERI Task has moved on since; re-derive the gaps from the code before relying on this list.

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

## Update 2026-11-18: the table re-derived from the code

The table above was written on 16/11 and is stale: PRs #355-#360 (parity steps 1-3), #384, `60370e310` and `c1a4f0115` («Task wave 2») landed since.
This update was made by reading `apps/brain-android/app-tasks` (Android), `apps/brain-android/core/tasks` (shared) and
`apps/brain-android/app-ios-task` + `apps/brain-ios/ERITask` (iOS), not by trusting the old rows. **iOS = the shared screens in
`:core:tasks` (`screens/`, `ui/TasksApp.kt`)**, so «has» below mostly means «common Compose, same code as Android's look».

Riepilogo (italiano): la maggior parte del divario di UI è chiusa. Mancano soprattutto cose che non sono schermate: i promemoria
**non suonano mai** su iPhone (l'editor li salva, ma nessuno li programma), l'app **non risincronizza** quando torna davanti,
non c'è la scheda Account (cambia token / esci), non si può condividere una lista già esistente né assegnare un task a una
persona, e non ci sono le viste Etichetta / Assegnati, Lavoro, Spesa, il trascinamento. Widget, share-in e push non sono possibili
con l'account Apple gratuito (servono extension, App Group, APNs).

Legend: **has** = works the same as Android; **partial** = exists, with the stated difference; **missing**; **n/a** = not possible
on iOS or not meaningful (reason given). Effort S/M/L. Priority for a daily non-technical user (P1 = they notice every day,
P2 = they notice within weeks or for shared use, P3 = rare or niche).

| # | Android feature (file) | iOS state | Where on iOS | Effort / how | Prio |
|---|------------------------|-----------|--------------|--------------|------|
| 1 | Natural-language quick add, it+en, chips (`QuickAdd.kt`, `QuickAddParser.kt`) | **has** | `domain/NaturalQuickAdd.kt`, `TaskList.kt` `QuickAddBar`; Android's parser is an adapter over it | done | - |
| 2 | Lists and smart views Inbox / Today / Upcoming / Overdue / Completed with counts (`TasksHome.TasksDrawer`, `TaskViews.kt`) | **has** | `screens/TaskDrawer.kt`, `domain/TaskBoard.kt` (`BoardView`) | done | - |
| 3 | «Assigned to me» view (`TaskView.Assigned`) | **missing** | `BoardView` has no such case | S, common | P2 (shared lists) |
| 4 | Label view and labels in the drawer (`TaskView.Label`, `TaskViews.labels`) | **missing**: labels show on rows and in the editor, a tap does nothing | `TaskRows.kt` | S, common | P2 |
| 5 | Search across all lists (`TaskScreens`) | **has** | `TasksModel.searchRows`, `TaskList.kt` | done | - |
| 6 | Header with subtitle and Today progress; empty states | **has** | `TaskList.kt` `viewSubtitle`, `EmptyState` | done | - |
| 7 | Task rows: ring check, due, late, sub-step count, labels, repeat, list dot, «not synced» | **has** | `screens/TaskRows.kt` | done | - |
| 8 | Assignee initials / «added by» / «completed by» on rows of shared lists (`TaskRows.kt`, `SharedLists.kt`) | **missing** (the model carries `assignedTo`, `createdBy`) | - | M, common | P2 |
| 9 | Swipe right = done, left = tomorrow, with Undo (`TaskRows.kt`) | **has** | `TaskRows.kt` `SwipeToDismissBox`, `TaskList.kt` snackbar | done | - |
| 10 | Drag to reorder / move to another day (`TaskRows.kt` `detectDragGestures`, `TasksViewModel.dropped`) | **missing**; the engine has `TaskOps.reorder` and `position` is merged by sync | - | M, common (long-press drag in a `LazyColumn`) | P3 |
| 11 | Undo snackbar for add, delete, done, snooze | **has** | `TaskList.kt` `TasksEvent` | done | - |
| 12 | Detail sheet, then full editor (`TaskSheet.kt`, `TaskEditor.kt`) | **has** | `TaskSheet.kt`, `TaskEditor.kt`: date picker, time, repeat presets and custom rules shown, reminder (none / at due / 10 min / 1 h / 1 day), priority, list, labels, subtasks, delete with confirm, autosave | done | - |
| 13 | Assignee picker in the editor / sheet (`TaskEditor.kt`, `TaskSheet.kt`) | **missing** | - | M, common | P2 |
| 14 | «Break into steps», «Plan the day» (ERI) (`PlanCard.kt`, `AskEri.kt`, `TasksViewModel`) | **has** (server calls `/v1/tasks/plan` and `/breakdown`) | `PlanCard.kt`, `TaskList.kt` `split` | done | - |
| 15 | Editor «ask ERI» buttons plan / break down / schedule that open the Chat app with a draft (`AskEri.kt`, Android intent) | **partial**: plan and break-down exist in-app; «schedule» and the hand-off to ERI Chat do not | - | S, needs a URL scheme of ERI Chat (Swift + the Chat agent) | P3 |
| 16 | New / rename / recolour / delete list; create a shared list with people (`ListDialogs.kt`) | **has** | `screens/ListDialogs.kt` | done | - |
| 17 | Share an **existing** list, change who can edit (`SettingsScreen.kt` `ShareDialog`) | **missing** (`TasksApi.shares/share` exist) | - | M, common | P2 |
| 18 | Per-list «notify me of the others' changes» (`SettingsScreen.kt`) | **has** | `TaskSettings.kt` | done | - |
| 19 | Settings: sync card (last sync, pending, store, Sync now), lists | **has** | `TaskSettings.kt` | done | - |
| 20 | **Account section** (who is signed in, change token, sign out, switch or remove a profile) (`AccountSection`) | **missing** in Task; Chat iOS has it (`ChatAccount.kt`). Today the only way out is deleting the app | - | S-M, common (`AccountSection` + a `LogoutHooks` that counts unsynced tasks and deletes the db file) | P1 |
| 21 | **Reminders as notifications** (`reminders/Reminders.kt`: AlarmManager, «Done» and «Snooze 1 h» buttons, reschedule on boot/clock change) | **missing**: the editor stores `reminders`, nothing rings; the settings seam `remindersSection` was never filled | - | M: planning in common (`reminders/ReminderSchedule`), `UNUserNotificationCenter` in `:core:tasks` iosMain, one line in `ERITaskApp.swift`. Exact alarms do not exist on iOS (a calendar trigger is exact enough) | **P1** |
| 22 | Reminders permission card (notifications on, exact alarms) (`SettingsScreen.kt`) | **missing** | - | S with #21 | P1 |
| 23 | Sync: periodic WorkManager job, on-edit debounce, network-back signal (`SyncWork.kt`, `SyncScheduler`) | **partial**: sync at start and after each edit (debounced), **not when the app returns to the front**: a change made on the other device is not seen until the app is killed and reopened | `TasksApp.kt` runs `syncNow()` once | S, common (`LifecycleEventEffect(ON_RESUME)`) | **P1** |
| 24 | Background sync / refresh | **n/a** now: needs APNs push (no entitlement on the free account) or `BGAppRefreshTask` (best effort, Swift, the system decides when) | - | M, Swift; not worth it before push | P3 |
| 25 | Offline-first store, three-way merge, offline banner | **has** | `SqliteTaskStore`, `SyncEngine`, `TaskMerge` | done | - |
| 26 | Onboarding / first run (token, QR, sign-in) | **has** | `TaskApp.kt` `Pairing` (shared `:core:onboarding`) | done | - |
| 27 | Voice dictation on the quick-add bar (`TasksHome` `RecognizerIntent`, orb) | **partial**: the orb focuses the field; the iOS keyboard's own microphone key dictates into it | `TaskList.kt` | M, iosMain (`SFSpeechRecognizer`, microphone + speech permissions in `Info.plist`) | P3 |
| 28 | Work list: tickets assigned to me from the work spaces (`WorkListScreen.kt`, `WorkTasks`) | **missing**; the data classes and `TasksApi.work()` are common | - | S-M, common | P2 only if the server has work spaces (`WorkTaskRules.inDrawer`), else P3 |
| 29 | Shopping list on Mealie (`ShoppingScreen.kt`, `ShoppingViewModel.kt`) | **missing**; `Shopping.kt` (rules, queue, remote) is common | - | M, common | P3 (only with Mealie) |
| 30 | Tablet split view ≥ 720 dp (`TasksHome` `BoxWithConstraints`) | **n/a**: the Xcode target is iPhone only (`TARGETED_DEVICE_FAMILY = 1` in `generate-xcodeproj.rb`) | - | S if an iPad build is ever added | P3 |
| 31 | Today widget (`widget/TodayTasksWidget.kt`, Glance) | **n/a on the free account**: WidgetKit is an extension and reads the store through an App Group | - | L, Swift; **paid account** | - |
| 32 | Share-in: «send text to ERI Task» (`SEND` intent filter in `AndroidManifest.xml`) | **n/a on the free account**: a share extension is a separate target and hands data over an App Group | - | M, Swift; **paid account** | - |
| 33 | Push for shared-list changes (`push/*`, UnifiedPush) | **n/a on the free account**: no APNs | - | M server + Swift; **paid account** | - |
| 34 | Open a task from outside: Android `VIEW` link; Siri / Shortcuts | **missing** (a notification tap opening its task comes with #21) | - | S for a `eritask://` URL scheme (Swift + `Info.plist`), App Intents are Swift | P3 |
| 35 | Notification channels, per-app notification prefs (`NotificationsSection.kt`, `NotifyPrefsCard`) | **n/a**: iOS has one switch per app in the system settings (the card in #22 points there) | - | - | - |

### What this means for the work

P1 (done in the PRs of this wave): reminders that ring (#21, #22), sync when the app returns to the front (#23), the Account
section (#20).
P2: share an existing list (#17), assignee and the Assigned view (#3, #8, #13), labels as a view (#4), Work (#28).
P3, with reasons: drag (#10: the swipe and the editor already cover reordering a day), Shopping (#29: only with Mealie), voice
(#27: the keyboard's dictation key works in the field), tablet (#30: iPhone only), background sync (#24: needs push), deep links
and Shortcuts (#34), «ask ERI» hand-off (#15).
Not possible on a free Apple account: widget (#31), share-in (#32), push (#33). They need the paid Developer Program
(App Groups, extensions, APNs).

Rows 19-25 of the 16/11 table: #19 voice → this update #27; #22 reminders → #21 (P1, built in the PR that carries this update);
#23 widget → #31; #24 push → #33; #25 tablet → #30.
