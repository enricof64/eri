## 550. ERI Brain for Android: Agenda is drawn by the shared screen of `:core:brainshell` (2026-11-25, branch `refactor/brain-agenda-shared`)

Step 2 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), first slice: Agenda. The audit called it a duplicate to delete; it is not. The shared `AgendaScreen` was a faithful but lighter twin of Android's `CalendarScreen`, so the shared one grew to the superset first, Android's screen was rewritten on top of it, and only then Android's copy was deleted. Android loses no function; its screenshots are byte-identical except the one change listed in 550.4.

### 550.1 What the shared screen gained (all behind defaults that keep iOS as it was)
- `AgendaHost`: what the app around the screen decides. `headerTop` / `headerBottom` (Android's title row sits 22 / 16 dp from the edge, iOS's 4 / 12), `splitAt` (width from which list and event sit side by side, as Android's tablet and foldable layout; iOS: `null` = never), `openMap` (Android fires a `geo:` intent with its «no app» toast; default: Apple Maps through the URI handler), `back` (a slot for the system back gesture that closes the open event; default: none).
- The event detail is Android's: 15 sp title bar, a close icon instead of the arrow in the side-by-side layout, body at most 720 dp wide, no empty calendar chip for a blank calendar name.
- The side-by-side layout with the «Tap an event for details» hint, and a fade between list and event (before an instant swap). `rememberSaveable` for the search toggle and its text (survives a rotation).
- `AgendaController.reset()` (another profile: forget the cache, the view and the open event, load again) and `AgendaController.preview(events, view)` (debug seam of the design gallery and the parity shots; the controller no longer loads after it). The Android `CalendarViewModel` is now a few lines: it owns one controller on `viewModelScope`, calls `reset()` on a profile switch and keeps the `preview` / `open` seams for the debug sources and the parity test.
- `AgendaMath.capitalized` and `AgendaMath.weekEnds`, the pure parts of the date labels, so they are tested in `commonTest` (the labels themselves need Compose resources).

### 550.2 Java time to kotlinx-datetime: the way chosen
Android's `AgendaMath` used `java.time.LocalDate` and the device locale (`EEEE d MMMM`, `d MMM`). The shared `AgendaMath` already counts days as epoch-day `Long` and takes the names of days and months from string arrays, so no `java.time` is needed and iOS is not touched by a new type: that is the route kept. Where the two disagreed, the resources were changed to Android's output, not the other way round: English `Wednesday 14 October` (was `Wednesday, October 14`) and `12 Oct – 18 Oct` (was `Oct 12 – Oct 18`); Italian month names lowercase in dates (`Mercoledì 14 ottobre`) and capitalised only at the start of a label (`Ottobre 2026`), which is also the correct Italian. Android's static `calendarColor(name)` (no palette) had no caller and is gone.

### 550.3 Strings: the comparison and the choice
Android's `cal_*` and `agenda_view_*` keys (and `cal_unavailable`) are removed; the shared `ag_*` keys stay and take Android's text where it was visible. Both columns are the English text.
- `ag_free_day`: «Nothing planned.» vs «Free day.» (Android kept: the shorter, same as Italian «Giornata libera.»).
- `ag_open_maps`: «Open in Maps» vs «Open in maps» (Android kept).
- `ag_no_match`: «…» vs “…” (Android kept; Italian keeps «»).
- `ag_next`: «Forward» vs «Next» (Android kept; a content description only).
- All-day label of an event row and of the detail: `sec_all_day` «All day» vs `card_all_day` «all day» (Android kept, the string of the Today card).
- `ag_tap_event`, `ag_close`: new (the hint of the empty detail, the close button of the side-by-side detail).
- `ag_back` («Back to the agenda») stays for the arrow of the narrow detail instead of Android's «Back»: it says more to a screen reader and nothing changes on screen.

### 550.4 Deliberate differences
1. Month header, English: the weekday initials were `L M M G V S D` in every language (hard-coded Italian); they now follow the language, `M T W T F S S`. Italian unchanged. Before / after: `agenda-month-light-en.png`.
2. Loading and error: Agenda now uses the shared box (skeleton lines, the shared error text and retry button) instead of Android's avatar skeleton and «Agenda unavailable». A request that hangs ends in the error state after the shared timeout instead of spinning for ever. Transient states: no screenshot.
3. A timed event whose end has no time shows only its start in the row (Android printed `00:00` for it); a UTC offset in an event's time is read with the shared rule (the phone's zone), the same result for normal events.
4. iOS (to be compiled on the Mac): the fade between list and event; the «no match» screen uses Android's tile (52 dp, icon in a rounded box) instead of the bare icon; the strings of 550.3 and the date formats of 550.2; `Next` instead of `Forward`. Nothing else changes: `AgendaHost()` defaults are the old values.

### 550.5 Checked
- `:core:brainshell:testDebugUnitTest` (AgendaMathTest 8: weekdays, ranges, month grid, multi-day, lanes, colour classes, the two new helpers; SectionLoadersTest 8, with `reset` and `preview`), `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`, `:core:brainshell:lintDebug`, `scripts/i18n-check.mjs`, `scripts/spec-sections.py`, in the `android-dev` container. The Android `AgendaMathTest` is gone (its cases were already in the common twin); its one non-Agenda test moved to `MemoryColorsTest` for the Memorie slice to take.
- `:androidApp:recordParityShots` on `origin/main` and on this branch, with three shots added to `BrainParityTest` (week, month, event detail): 16 Agenda shots (day, week, month, detail; light / dark; en / it). 12 byte-identical; month en (2) differ only in the weekday initials (550.4.1); week (4) differ only in the red current-time line, which sits where the clock was when each run took its shot.

### 550.6 Not checked
- No emulator run: the tablet split (`splitAt`, 840 dp), the back gesture and the `geo:` intent were read, not seen (the Robolectric shots are phone width and do not press back).
- iOS: nothing compiled for Kotlin/Native here (`ios-build.yml` on CI, or the Mac); the new code is `commonMain` only, with `AnimatedContent`, `rememberSaveable` and Material 3 `Surface` / `VerticalDivider`, all already used by other shared screens.
