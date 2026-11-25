## 509. ERI Task for Android draws screens of `:core:tasks` (2026-11-25, branch `refactor/share-task-ui`)

Audit step 3 (`audit-condivisione-codice-20261125`): after the engine (505), the UI. `:app-tasks` kept its own copy of screens that `:core:tasks` already had for iOS (the iOS ones were a port of the Android ones, then drifted). This step moves Android onto the shared screens wherever they are the same, and moves the Android-only screens into `commonMain`, with no change to what the Android user sees. It is done in groups; each group was checked with the Android reference screenshots (`recordParityShots`, 18 states, light/dark, en/it) before and after.

### 509.1 What Android now draws from `:core:tasks`
- **Kit**: `TaskKit` (round check, grouped card segment, overline, screen heading, meta chip, list dot, `accent`) is one file in `commonMain`, public. It gained Android's `SquareCheck`, the on/off state description of the check, the tappable subtitle of `ScreenHeading` and `TaskTopBar`. `Banner` and `EmptyState` are public.
- **List dialogs**: `NewListDialog`, `EditListDialog`, `DeleteListDialog` are Android's (same look: Material text styles, spinner while people load). They take `api: (suspend () -> TasksApi)?` like the iOS call sites; Android passes `TasksContainer.screenApi`.
- **Work list**: `WorkListScreen` (public) with an `errorColor` parameter (Android shows the error in the secondary text colour, iOS in red). Links go through `LocalUriHandler`: Android provides one that opens `brain://` tickets in ERI Brain only (explicit package) and everything else with `ACTION_VIEW` (`SecondBrainLinks.kt`).
- **Plan of the day**: `PlanCard` was identical; the Android copy is gone.
- **Shopping**: `ShoppingScreen` / `ShoppingContent` moved from `:app-tasks` to `commonMain` (Mealie list, tiles by aisle, pull to refresh, «Clear picked»). iOS does not show it yet (nothing opens it); the view model was already shared (505).
- **Shared lists**: `Avatar`, `MemberAvatars`, `attributionLine`, `assigneeLabel`, `AssigneePicker` and `CreateSharedListDialog` moved to `commonMain`.
- Strings: the keys these screens use are in `composeResources` (en, it) with Android's wording and gone from `res/` when nothing else used them.

### 509.2 Visible changes on iOS (the same code, so unavoidable)
- The new-list / edit / delete dialogs use Android's text styles and the spinner; error and delete buttons are the Material error colour instead of the palette rose.
- Italian «Niente assegnato a te.» in the Work list (it was «Niente è assegnato a te.»).
- The check of a task has a state description («✓» / «○») for screen readers.

### 509.3 Left in `:app-tasks` on purpose (next steps)
- `TasksHome` (host: wide two-pane, shopping, voice pill, token banner, snackbars, back gestures), `TaskScreens` (list + drawer with shopping, members, work), `TaskRows` (drag to reorder, swipe, `java.time`), `TaskSheet`, `TaskEditor` (notification and exact-alarm permissions, ask-ERI intents), `QuickAdd` (long-press pill, used by Shopping), `SettingsScreen`, reminders, push, widget, `MainActivity`. Each differs from its shared twin in more than wording (day formatting on `java.time` against the resource-based one, parameters, drag), so the twin has to be made a superset first.
- iOS `TasksModel` / `TaskList` are not rewired to `TasksViewModel`: no Mac in this session to check that iOS behaves the same.
