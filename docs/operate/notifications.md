# Notifications: which app, what the lock screen shows

SPEC §769. Everything the server pushes to a person goes through one function
(`notify()`); this page says where it lands, what it shows on a locked phone,
and how to undo each change.

## Which app shows what

| Event | App | Why |
|---|---|---|
| **Approvals** (server actions, MCP tools, ERI Code, anything) and their outcome | **ERI Chat** | One place to approve. If no Chat phone is registered with an *approver* token the request goes to ERI Brain instead, because Chat's «Approva» would be refused (403) |
| ERI's answers, finished background work, follow-ups, timers, ERI Code sessions | ERI Chat | They are conversations |
| **Morning briefing** and the **newsletter** | ERI Chat | They are written into a chat («ERI Agenda», «ERI News») and the notification opens it. If the chat could not be written, ERI Brain shows the text |
| Note reminders / shared-list changes | ERI Note / ERI Task | |
| **Check-ins** (Sì / Rimanda buttons on the notification) | **ERI Task** (SPEC §775); ERI Brain, without buttons, while Task has no registration for the profile | The buttons answer from the notification, no app opens |
| Birthdays, calls, «serve te», proactive and infrastructure alerts, mail | ERI Brain | |

If the app that owns a notification has no registered phone, the notification
goes to ERI Brain (the delivery result says `app_fallback`). Nothing is lost.

Silent refreshes of the widget and of the note list are not notifications: they
use `send_data()` and are not archived.

## Where each recurring message is configured

SPEC §876. With `AUTOMATIONS_LIST_ENABLED=1`, `GET /v1/automations` lists every recurring job that can message
you, with where it runs, who executes it, where its result goes, your own time and next run, and where to edit it.

| Message | Runs from | You change it in |
|---|---|---|
| Morning briefing | host cron, every 15 minutes between 06:00 and 10:45 | Settings > Notifications (on/off, time) and the Agenda preferences (days, sections) |
| ERI News edition (morning, evening) and feed reading | host cron | Settings > News |
| Birthday reminders | host cron, once a day | the operator (`BIRTHDAY_USERS`, the crontab); **per contact**, the switch on the contact card (see [birthdays](../dev/eri-pim-special-dates.md#birthday-reminders-are-a-per-contact-choice)) |
| Weekly self-review | host cron, due test per person | the Self-review tab (mode, day, time) |
| Your scheduled tasks | the in-process scheduler | Scheduled tasks |
| Work-space routines you created | the same scheduler | the project's Routines |
| Scheduled ERI Code sessions | the ERI Code scheduler (`CODE_SCHEDULES=1`) | ERI Code |

System jobs are shown in the list but cannot be edited there yet. With `AUTOMATIONS_DELIVERY_ENABLED=1` a scheduled
task can name where its result goes (`delivery`: `push`, `chat`, `whatsapp`; `mail` is not available yet). Without a
list a task behaves as before: a chat message plus one notification of category `job` on the channel you chose for
that category. The chat message is always kept; WhatsApp goes only to your own chat.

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
| `NOTIFY_APPROVALS_APP` | `chat` | `brain` — approvals go to ERI Brain again |
| `NOTIFY_OWNERSHIP` | `table` | `legacy` — the pre-§769 guess from the deep link, approvals included |
| `NOTIFY_LOCKSCREEN` | `generic` | `full` — the apps show the full text on the lock screen again |

## Before you rely on it

1. **Approvals in Chat need Chat's token to be an approver** (`OPS_APPROVER_TOKENS`
   in `brain-assist.env` lists the tokens). Until it is, MCP and server-action approvals
   keep arriving in ERI Brain: that is the fallback working, not a bug. Check with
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

## Digest, quiet hours, read sync, measure (SPEC §775)

- **Digest.** Proactive infrastructure notes and script/diun/n8n pushes that are not urgent are held and sent as **one «Riepilogo» push at 09:30 and 18:30 (Europe/Paris)**. Urgent ones (priority warning/critical, category alert), approvals, answers, timers, reminders, check-ins, the briefing and the newsletter go out at once, at any hour. The newsletter is its own push, never in the digest.
- **Quiet hours 22:00–07:00** only delay the digest; they hold nothing else.
- **Read on one device = gone from the others.** Reading in the archive, «read all» or deciding an approval sends a silent `dismiss` to the person's other phones (Android Brain/Chat/Note/Task). iPhone and desktop do not get it yet.
- **Duplicates.** The same event with the same `dedupe_key` is delivered once (6 h); an identical automatic notification within 2 minutes too.
- **Measure.** `GET /v1/internal/status` → `delivery`: per app, pushes sent, how many the app acknowledged, median and p90 seconds. This is the data to decide on a second channel (FCM). It counts «the app received it», not «the person saw it».

| Variable | Default | Does |
|---|---|---|
| `NOTIFY_DIGEST` | `1` | `0`: nothing is held, everything goes out at once |
| `NOTIFY_TZ` | `Europe/Paris` | The zone of the slots and of the quiet hours |
| `NOTIFY_DEDUPE_S` / `NOTIFY_DEDUPE_KEY_S` | `120` / `21600` | Dedup windows (content / explicit key); `NOTIFY_DEDUPE_S=0` turns the content one off |

Per person (no screen yet): the `digest` block of the notify preferences, `{"enabled": true, "times": ["09:30","18:30"], "quiet": ["22:00","07:00"]}`. Without a block the defaults apply; nobody's block is written for them.

Run the digest by hand: `POST /v1/internal/jobs/notify-digest` (the proactive worker does it every minute; with `PROACTIVE_ENABLED=0` use the job from the host cron every 15 minutes: `*/15 * * * * bash /mnt/cache/appdata/brain-assist/cron-job.sh notify-digest`).

**Check on a phone** (nothing here has been tried on one): (1) a check-in in ERI Task shows «Sì» and «Rimanda», pressing one makes the notification go and the check-in answered in the web «Check-in» list; (2) read a notification in ERI Brain on one phone and see it disappear from ERI Chat/Task on the other; (3) at 09:30 one «Riepilogo» appears; (4) put ntfy under battery restrictions and see whether `delivery.shown_rate` drops.
