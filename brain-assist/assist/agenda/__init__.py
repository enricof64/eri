# SPDX-License-Identifier: MPL-2.0
"""ERI Agenda (SPEC §35): the morning brief and the planning agent's tools.

- `prefs`  — per-user brief preferences (sections, days, phone calendar),
             next to the briefing time/opt-in of `notify.py`
- `phone`  — the SHORT-LIVED cache of the phone's work-calendar events
- `brief`  — the brief's extra sections (phone calendar, dinner and shopping
             list from ERI Chef, important mail), the full text and the
             «ERI Agenda» conversation it is posted to
- `slots`  — free-slot arithmetic (pure)
- `availability` — bookable start times across zones and DST (pure; SPEC 951)
- `ics`    — a VEVENT writer for downloads and invitations (pure; SPEC 951)
- `routes` — `/v1/agenda/*`

The scheduling is the existing morning briefing job (`jobs.job_briefing`,
host cron every 15 min between 6 and 11): it now composes the brief through
this package. Nothing here schedules on its own.

Phone calendar, privacy (SPEC §35.3). A work calendar (Exchange, Outlook,
Google Workspace) often lives only on the phone, synced by Android. It is
read on the phone, from the calendars the user ticked, in two ways:

1. live: the app's `calendar_events` device tool, called by the model in a
   conversation while the app is connected; nothing reaches the server
   except the tool result of that turn;
2. for the morning brief, when no session is open: the app (WorkManager,
   ~30 min before the brief) posts a MINIMAL payload — title, start, end,
   all-day flag, location, calendar name; never descriptions, attendees or
   links — to `POST /v1/agenda/phone-events`. It is kept IN MEMORY only
   (never on disk, never in the Second Brain, never logged), for at most
   `AGENDA_PHONE_TTL_S` (default 12 h), and it is dropped as soon as the
   brief that used it has been composed. A restart of brain-assist loses
   it: the brief then says the work calendar was not available.
"""
