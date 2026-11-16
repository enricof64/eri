## 240. ERI Task on iOS: parity with Android, step 1 (2026-11-16, branch `feat/ios-parity-task-1`)

Audit and plan: `docs/design/2026-11-16-ios-parity-task.md` (gap table, 25 rows). This step:

- **Natural-language quick add in common code.** `NaturalQuickAdd` (`:core:tasks` `commonMain`) is the Android parser of §36.5 ported to
  kotlinx-datetime (Italian and English, offline). The Android `QuickAddParser` is now a thin adapter that maps its result onto the
  Android `Due`; `QuickAddParserTest` (unchanged) and the new `NaturalQuickAddTest` (same cases, also run on the iOS simulator:
  the regexes use lookbehind and `\p{L}`) prove the two behave the same. `fold` in common is an accent table for Latin letters.
- **iOS screens.** The quick-add bar is Android's card: live chips (date, time, list, priority, labels, repeat, reminder) above the field and a
  round send button; the added task carries priority, repeat, labels, reminder, timed due and the written `#list` (`TaskOps.addParsed`).
  Search across all lists, header subtitle («Mon 16 Nov · 2 of 6 done», «N tasks») with the progress line on Today, empty states with
  a hint. Strings en/it.
- **Dev seams (debug builds only).** `-eriDevFixture YES` (invented tasks in a throwaway database, no server), `-eriDevView <key>`,
  `-eriDevSearch <text>`, `-eriDevDraft "<text>"`, `-eriDevOpen "<title>"`.
- **Not done in this step:** drawer, detail sheet, editor extras (labels, repeat, reminders, date picker), settings and list management,
  shared lists, shopping, work, onboarding (waits for `:core:onboarding`), local notifications, widget (see the audit).

