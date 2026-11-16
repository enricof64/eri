## 266. iOS ERI Brain wave 2: Agenda views and Notifications as on Android (2026-11-16, branch `feat/ios-wave2-brain-1`)

No server change: the app reads `/v1/app/calendar` and `/v1/app/notifications` as Android does. Everything is in `:core:brainshell` (common Compose), so Android is untouched.

### 266.1 Contract

- **Agenda**: Giorno / Settimana / Mese like Android's `CalendarScreen`. The maths is a common twin of Android's `AgendaMath` (`sections/AgendaMath.kt`): epoch-day numbers instead of `java.time`, the same
  ranges (the day view loads its week, the month view whole Monday-first weeks), the same shift rules (a month keeps the day, clamped), multi-day events on every day they cover (all-day ends are exclusive,
  a timed event ending at 00:00 ends the day before), the same greedy lanes for the 08-22 week grid, the same calendar colour classes (family aqua, work lilac, personal amber, birthdays lilac).
  `AgendaController` fetches one range at a time and caches it; a failed refresh keeps the old events. An event with a UTC offset is put in the phone's zone (kotlinx-datetime), one without is read as local.
  Names of weekdays and months come from string resources (en/it), never from a locale. The event detail shows the calendar, date and time, a «Open in Maps» button (`maps.apple.com`) and the description.
  Search filters summary, location and description; the chips hide a calendar.
- **Notifications**: filter chips (All, Unread, Brief, Reminders, Alarms, Messages, System, Approvals; applied to the loaded page), day groups (Today, Yesterday, the long date), cards with the 36 dp icon tile, the time, the read dot,
  the category pill, expand/collapse, «N to read» and «Mark all read». A notification whose link is `brain://notifications...` (or none) expands in place, any other link is followed by the router. Swipe-to-delete and the
  approvals strip of Android are not ported yet.
- **UI QA harness**: `scripts/ui-qa` has two new commands, `openurl <url>` (opens a `brain://` link from outside the app and taps «Open» in the system dialog) and `expect <text>`, and a ready `deeplinks.txt`.

### 266.2 Tests and what is verified

`AgendaMathTest` (ported from Android's, plus zones and the weekday maths) and `SectionLoadersTest` (the agenda asks for the week of today, caches it, shifts) run in `:core:brainshell` on the JVM and on the simulator.
The screens were looked at on the iOS simulator in English and Italian (the PR text lists what was seen).
