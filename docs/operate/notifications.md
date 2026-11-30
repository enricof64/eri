# Notifications: which app, what the lock screen shows

SPEC §769. Everything the server pushes to a person goes through one function
(`notify()`); this page says where it lands, what it shows on a locked phone,
and how to undo each change.

## Which app shows what

| Event | App | Why |
|---|---|---|
| **Approvals** (server actions, MCP tools, ERI Code, anything) and their outcome | **ERI Chat** | One place to approve. If no Chat phone is registered with an *approver* token the request goes to Second Brain instead, because Chat's «Approva» would be refused (403) |
| ERI's answers, finished background work, follow-ups, timers, ERI Code sessions | ERI Chat | They are conversations |
| **Morning briefing** and the **newsletter** | ERI Chat | They are written into a chat («ERI Agenda», «ERI News») and the notification opens it. If the chat could not be written, Second Brain shows the text |
| Note reminders / shared-list changes | ERI Note / ERI Task | |
| Check-ins (Sì / Rimanda), birthdays, calls, «serve te», proactive and infrastructure alerts, mail | ERI Second Brain | |

If the app that owns a notification has no registered phone, the notification
goes to Second Brain (the delivery result says `app_fallback`). Nothing is lost.

Silent refreshes of the widget and of the note list are not notifications: they
use `send_data()` and are not archived.

## What the lock screen shows (Android)

By default the apps show **a generic line** («New notification», «Approval
needed») on a locked phone and the real title and text once unlocked. A timer
is always shown in full. Android decides which version to show from the user's
own setting (*Settings → Notifications → Notifications on lock screen*):

- «Show all notification content» → the full text is shown whatever the app asks;
- «Hide sensitive content» (or the work-profile equivalent) → the generic line.

So a phone that shows everything keeps showing everything: change that setting
on the phone, not on the server. On iPhone the system's *Show Previews* does the
same job; the server does not hide the text itself (it would also hide it when
unlocked).

## The three switches

Set in `brain-assist.env`, then restart `brain-assist`. None of them needs an
app update.

| Variable | Default | Roll back with |
|---|---|---|
| `NOTIFY_APPROVALS_APP` | `chat` | `brain` — approvals go to Second Brain again |
| `NOTIFY_OWNERSHIP` | `table` | `legacy` — the pre-§769 guess from the deep link, approvals included |
| `NOTIFY_LOCKSCREEN` | `generic` | `full` — the apps show the full text on the lock screen again |

## Before you rely on it

1. **Approvals in Chat need Chat's token to be an approver** (`OPS_APPROVER_TOKENS`
   in `brain-assist.env` lists the tokens). Until it is, MCP and server-action approvals
   keep arriving in Second Brain: that is the fallback working, not a bug. Check with
   `GET /v1/app/notify/prefs` (`push_apps`) and by asking ERI for something that needs approval.
2. The lock-screen text depends on each phone's setting (above): look at a real locked phone.
3. iPhone: nothing here has been tried on a device; APNs needs the `.p8` key
   ([apns-setup.md](apns-setup.md)).

## Looking at it

The archive («Notifiche» in the apps) lists every notification with its source; check-in and
shared-list events now appear there too. `GET /v1/internal/status` (the same internal
token as the other `/v1/internal` calls) has `notify.owner`: how each notification since the
last restart found its app. `source` and `category` are the table; `link` and `default` are the
documented fallback, and a growing `default` means a sender without a row.
