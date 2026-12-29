# Notifications: each app owns its own

Owner decision (28/12/2026): ERI Brain stops being the one place every notification lands. ERI Chat, ERI Mail, ERI Note, ERI Task (and,
later, ERI Phone and ERI Finance) each show their own notifications, from their own channels, and a tap opens that app.

## Current state (verified against `main`)

| Piece | Where | What it does today |
|---|---|---|
| Delivery | `brain-assist/assist/notify.py` `notify(app=...)`, `push.py` `send_push` | `app` is `brain` / `chat` / `notes` / `tasks` / `mail` / `phone` (`push.APPS`). One UnifiedPush registration per app and per device (`app_of(registration)`). |
| Fallback | `push.send_push(fallback=True)` | An app with no usable registration used to fall back to the Second Brain registration (`app_fallback: true`). **This is how new-mail alerts ended up in ERI Brain.** `notify(app_fallback=False)` now turns it off per call; the mail alert uses it. |
| Mail wake-up | `brain-assist/assist/mailclient/events.py` `announce()` | After an incremental sync pass, `MAIL_EVENTS_ENABLED` records a `new_mail` event and, with `MAIL_NOTIFY_NEW` too, calls `notify(app="mail")`. Body is a count (`N new mails`); the link is `brain://mail?mailbox=<opaque id>`. Quiet hours are the digest's: held, then one summary. |
| Android receivers | `AppPushService` subclasses: `BrainPushService`, `ChatPushService`, `NotesPushService`, `TasksPushService`, `MailPushService` | Each app registers its own endpoint (`*PushManager`, instance = profile id) and builds its own notification. ERI Phone and ERI Finance have no push receiver yet. |
| Brain router | `core/network/.../nav/BrainRoute.kt` | Every `brain://` link is parsed here. `MainActivity` hands chat, projects, files links to the owning app (`ChatHandoff`, `FilesHandoff`). Before this change `brain://mail` was `Unknown`: toast «Link non riconosciuto: apro Oggi». |

## ERI Chat (done)

* **Server policy in one place.** `notify()` takes the app's own policy when the caller says nothing (`notify_owner.no_fallback`; env
  `NOTIFY_NO_FALLBACK_APPS`, default `mail,tasks`): the listed apps never fall back to ERI Brain. ERI Chat is **not** in the default list on purpose:
  it also carries the briefing, the news and the approvals, so a person who has not switched push on in ERI Chat would lose them. Switch it on with
  `NOTIFY_NO_FALLBACK_APPS=mail,tasks,chat` once every phone has ERI Chat registered.
* **Mark read.** A conversation notification has Open and Mark read (a broadcast to ERI Chat's own receiver: clears this phone's unread dot, tells the
  server's seen cursor, removes the notification). A typed reply stays in the conversation, one tap away (no inline reply: it would need a second send path).
* **Settings.** Settings > Notifications has a button to Android's channel page for answers, approvals and other, and a line on quiet hours.
* **Grouping.** Not added: each conversation already has one notification that a newer answer replaces, and the launcher badge counts the drawer, so an
  extra summary per group would add a number nobody opened.

## What changed for ERI Mail (this PR)

* **Only ERI Mail shows new-mail alerts.** The server no longer falls back to ERI Brain when ERI Mail is not registered (nothing is sent; the
  periodic check in ERI Mail covers a phone without push).
* **The push stays data-free.** It carries a count and an opaque mailbox id, never a subject or a sender (the push gateway sees only that).
* **The preview is built on the phone.** On the wake-up, ERI Mail asks the server (its own request, its own token) for that mailbox's unread
  conversations and shows sender, subject and first line: one notification per conversation (up to 5), grouped per mailbox with a summary
  («N new mails»). If the request fails, or the preview setting is off, it shows the count only.
* **Per-mailbox settings.** One Android notification channel per mailbox (created on first use, named after the mailbox), so sound and mute are
  set per mailbox in Android's own page; Settings > New mail has a button to it and a switch «Show a preview in the notification» (default on).
  Quiet hours stay the server's (held and summarised) plus Android's own Do Not Disturb. The Android 13+ notification permission is asked only
  when the alert is switched on (unchanged).
* **Lock screen.** Private with a generic public version, as before; the preview shows once the phone is unlocked unless the person allows more in Android.
* **Buttons.** Mark read and Archive (only on a mailbox that takes writes). They call the server for that conversation and remove the notification.
  Reply is not a button: the tap opens the message, where Reply is one tap.
* **Links.** `brain://mail`, `brain://mail?mailbox=<id>` and `brain://mail/<mailbox>/<conversation>` (`MailLink`, ids only, validated). ERI Mail
  registers the scheme in its manifest and opens the conversation after the app lock. ERI Brain parses it (`BrainRoute.Mail`) and hands it to
  ERI Mail by package (`MailHandoff`); with ERI Mail not installed it says so instead of «unknown».

## ERI Task (done)

* **Only ERI Task shows task alerts.** Shared-list changes (`tasks:shared`) and check-ins now send with `app_fallback=False`: without an ERI Task
  registration nothing goes to ERI Brain (ERI Task checks again when it is opened). The in-app switch text says so.
* **Own channels, own settings.** Shared lists (`shared_lists_v1`) and reminders (`reminders`); Settings > Notifications has a button to Android's
  channel page for each (sound, mute, per-channel Do Not Disturb) and a line on the server's quiet hours.
* **Grouping.** One Android group per shared list (`TasksNotifLogic.groupKey`) plus a summary that carries no list name, person or title.
* **Buttons.** Check-ins keep Yes / Snooze (a broadcast to ERI Task's own receiver); task reminders keep Done / Snooze 1 h (local alarms). A shared-list
  alert has no button: the tap opens the list or the task.
* **Links.** `brain://tasks/list/<key>[/task/<uid>]` opens ERI Task (the tap is an explicit intent); ERI Brain's own Tasks section is unchanged.
* **Not done here.** The shared-list push still carries the batch text (it is also what the archive, the iPhone and the browser show); moving it to a
  count-only push with a preview built from the phone's own sync is a separate server contract change.

## Plan for the other apps

1. **Server: topic per app, no silent fallback.** Add a per-category `app_fallback` policy in `notify_owner` (today only the mail alert opts out):
   chat/notes/tasks events go to their own app and fall back to ERI Brain only while the app is not yet registered, with `app_fallback` in the
   outcome so a dashboard can count the stragglers; drop the fallback once nobody uses it. Registrations already are per app (`APPS`).
2. **ERI Phone**: add an `AppPushService` subclass + `PhonePushManager` (instance = profile id, app `phone`), channels `calls_missed`, `calls_voicemail`,
   `calls_assistant`; move the `brain://calls` and `brain://caller` links to the app (a `PhoneHandoff` next to `ChatHandoff`).
3. **ERI Finance**: add `finance` to `push.APPS`, a receiver and channels (`budget_alerts`, `tax_deadlines`, `sync_issues`); links `brain://finance/...`
   with ids only; Brain hands them over like mail.
4. **ERI Chat / Note / Task**: they already have receivers and their own channels (`ChatPushChannel`, `NotesNotifier`, `TasksNotifier`). Add the same
   Settings entry as ERI Mail (a switch per category and a button to Android's channel page), then remove the corresponding Brain-side builders.
5. **ERI Brain** keeps only what is not an app's: briefing, Today, approvals, infra alerts. Its Settings lists which app owns which category.
6. **Compatibility.** Until an app is updated its notifications keep arriving in ERI Brain through the fallback; the route table in `BrainRoute`
   keeps handing links to the owning app when it is installed and says so when it is not.

## ERI Phone (done)

* **The notes of processed calls are ERI Phone's** (`calls` source, owner `phone`, `app_fallback=False`): «Call with … saved» / «could not be processed» no longer
  appear in ERI Brain. They have their own channel (`call_notes_v1`); the tap opens the Recents list.
* **Missed calls** keep being ERI Phone's local notifications (`CallNotifications`: Call back and Message buttons, own channel); the assistant's incoming call is
  unchanged (`AssistantRingNotifier`).
* **Not done here.** A «Call back» button on the call-note notification (the push carries no number, by design); a Settings entry for the new channel
  (the Android channel page already lists it).

## Not verified on a real phone

Notification text, grouping, the buttons and the tap target were checked with unit tests of the pure parts (selection, clipping, ids, links) and
a build; they have not been seen on a device (Android 13+ permission prompt, the lock screen version, per-mailbox channel names, the handoff from ERI Brain).

## ERI Note (done)

* **Only ERI Note shows note reminders.** The reminder is sent with `app_fallback=False`: with ERI Note's push off nothing goes to ERI Brain.
* **Own channel for reminders** (`note_reminders_v1`, heads-up) next to the shipped `notes_v1`; Settings > Notifications has a button to Android's page for each.
* **Button.** A reminder of one note has «In 1 h»: a new reminder for the same note one hour on, created from the phone with ERI Note's own token; no app opens.
* **Links.** `brain://notes/note/<id>` opens ERI Note (unchanged).

## ERI Finance (done: receiver and channels; no alert is produced yet)

* `finance` is a push app of its own (`push.APPS`, aliases `eri-finance`, `eri_finance`; `PushApp.FINANCE`), so a registration made with it is no longer refused.
* ERI Finance has a UnifiedPush receiver (`FinancePushService`, not exported), one channel per kind (`budget_alerts_v1`, `tax_deadlines_v1`, `sync_issues_v1`)
  and a notifier that writes the sentence on the phone from a **kind and a count** (`brain://finance/<budget|tax|sync>`, body = a number). A figure, an account or a
  payee sent by the server is never shown. The tap opens the app, which asks for the lock first (the intent carries no data and no extra).
* **Not done here.** No server component sends these alerts yet, and the Settings switch that registers the phone (like ERI Mail's) is not in this change, so the
  receiver stays inert until both exist. Approvals asked for finance actions keep going to ERI Chat.
