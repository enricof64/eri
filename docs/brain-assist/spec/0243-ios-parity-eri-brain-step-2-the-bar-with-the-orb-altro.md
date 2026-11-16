## 243. iOS parity, ERI Brain, step 2: the bar with the orb, «Altro», Notifiche, Memorie, Agenda, Diario (2026-11-16, branch `feat/ios-parity-brain-2`)

- **The bar is Android's:** `BrainNavBar` (common since §204) with five slots, Oggi · Agenda · [orb ERI] · Memorie · Altro, glass background, the orb raised 30 dp (`NavOrb`, §239), «ERI» under it,
  the unread count as a badge on Altro, selected = t1 plus filled icon. `ShellTab` is now `TODAY, AGENDA, CHAT, MEMORIES, MORE`; a section of «Altro» is `ShellState.sub` (`MoreSection`: NOTIFICATIONS, JOURNAL,
  SETTINGS) with `from` = the tab it was opened from, so the arrow goes back there (Android's `ShellNav`). `brain://profiles` still opens Settings, `brain://memories|journal|notifications` open their screens,
  every other unknown link lands on Oggi as before.
- **Oggi** gets Android's top bar (28 dp orb with the time-of-day bias, «ERI Brain», bell with the unread badge, avatar with the profile's initials → Settings) through a new optional `topBar` slot of `TodayScreen`
  (default empty: nothing else changes). The orb shows THINKING while the chat answers.
- **Screens, all common Compose over `SectionsApi` (no new endpoint):** Notifiche (archive, grey/read marks, «mark all read», tap opens the item's `brain://` link; pull-to-refresh), Memorie (list and search, 400 ms debounce),
  Agenda (the next 14 days grouped by day), Diario (entries with summary and mood), «Altro» («Il tuo Brain»: filter field, groups, tiles; only sections that exist on iOS). One `Loader<T>` (Loading / Loaded+refreshing /
  Failed with the 401 case) behind all of them; `SectionLoaders` per profile owns the unread counter, refreshed on start and when the app returns to the foreground (pull-first: APNs needs the paid account).
- `BrainRepository.sections()` (additive, `:core:network`) returns the active profile's `SectionsApi`. `BrainShellEnv` gets `sections` and `today` seams (the iOS app passes the device's local date).
- **Debug-only launch arguments** (`:app-ios-brain`, ignored in release): `-eriDevTab today|agenda|eri|memories|more|notifications|journal|settings`, and `-eriDevFixture YES` now also scripts the sections (invented data).
- **Tests:** `ShellRouterTest` (13: the bar, sections, back rules, links), `SectionLoadersTest` (6), `SectionDatesTest` (3), all JVM; `compileKotlinIosSimulatorArm64` of `:core:brainshell` and `:app-ios-brain`.
- **Verified on the Mac:** the three suites also as `iosSimulatorArm64Test`; screenshots of Oggi, Altro (en, it), Notifiche, Agenda, Settings, chat list, dark Oggi. Not verified: taps, orb hold, composer above the bar in an open conversation.

### 240.1 Editor (step 2, branch `feat/ios-parity-task-2`)
The task editor gains what Android's has: a date picker dialog, time of day chips (none, 09:00, 12:00, 18:00), the repeat choices
(none, daily, weekdays, weekly, monthly, yearly; a custom rule from the quick add is kept and described), the reminder
(none, at the due time, 10 min, 1 hour, 1 day before; needs a time) and labels (add, remove). All autosave like the rest.

