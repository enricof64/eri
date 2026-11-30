## 775. Notifications: dedup, synced dismiss, digest, check-in actions, delivery measure (2026-12-01, branch `feat/notify-delivery`)

Phase 2 of the notification plan, after §769 (who owns an event, one exit, private lock screen). Everything here is a **default the server can change per person or by env**, and none of it needs a client update to be switched off.

### 775.1 Deduplication

`notify(..., dedupe_key=)`: the same key within `NOTIFY_DEDUPE_KEY_S` (6 h) is delivered once; the second call returns the first one's `notification_id` with `deduped: true` and sends nothing. Automatic notifications (category `job` or `alert`) are also deduplicated by content (source, title, text, link) for `NOTIFY_DEDUPE_S` (120 s; `0` turns it off): a job retried by a cron, a sender that fires twice. What a person asked for (`message`, `reminder`, `approval`, `briefing`) is never deduplicated by content. The key is stored on the archive row (`dedupe_key`). `notify.STATS["deduped"]` counts it.

### 775.2 Dismiss synced between devices

Reading a notification (`POST /v1/app/notifications/{id}/read`, `read-all`, or an approval being decided) sends a silent push `{"type":"dismiss","title":"ERI","body":"<id>,<id>…"}` to every app the person has a registered phone for (`notify.dismiss`, up to 50 ids per push). Clients cancel the notifications whose archive id is listed (`AppPushService`, using the stamping and `NotificationSweep` of §768): Brain, Chat, Note and Task on Android. The device that read it gets the push too and finds nothing to do. An app that does not know `dismiss` ignores it. Not done: iOS (a silent APNs push needs a background-push entitlement the apps do not have) and the desktop (it polls the archive, §761). An approval's request row is marked read when the approval is decided (it stayed «unread» for good before).

### 775.3 Digest and quiet hours

`notify_policy.is_digestable`: category `job`, source `proactive:*` or `push:*`, priority not `warning`/`critical`: held, not sent (archive status `queued`, `queued: true`, counted as delivered). `notify_digest.flush_due` (the proactive worker every minute, or the `notify-digest` job) sends **one** push per person at each slot — default `09:30` and `18:30`, `Europe/Paris` — summing up what was held before that slot (title «Riepilogo: N avvisi», up to 8 lines, link `brain://notifications`); the summed rows are marked read and point at the digest (`digest_id`). **Quiet hours** (default `22:00`–`07:00`) only delay the digest; nothing else is held: approvals, answers, timers, alarms, reminders, check-ins, the briefing and the newsletter (its own push, not in the digest) go out at once at any hour.

Defaults and how to change them: env `NOTIFY_DIGEST=0` (off), `NOTIFY_TZ`; per person, the `digest` block of the notify preferences (`enabled`, `times` up to two `HH:MM`, `quiet` `[from, to]`), written with `notify.set_user_section(uid, "digest", …)`; there is no screen for it yet. Nothing is written for anyone at registration: the defaults apply to a person with no block (so to a new person too), and no existing person's block is touched.

### 775.4 Check-ins in ERI Task

`checkins` sends with `app=tasks` (owner table: `checkin` → Task). **While ERI Task has no registration for that profile the push goes to Second Brain, as before** (no buttons there). In ERI Task the notification has the server's buttons (`checkin.actions`: «Sì», «Rimanda 15 min») as broadcasts to `CheckinActionReceiver`, which calls `POST /v1/checkins/{id}/answer` with the profile that received the push and, on success, cancels the notification; on failure it stays. The tap opens ERI Task on its home (`brain://checkin/<id>` is not a Task link). The client validates the id and keeps only the answers `yes`, `no`, `snooze`. Not done: iOS (a notification category with actions) and desktop.

### 775.5 Delivery measure

Every push that a push channel took records `app` and `sent_at` on its archive row. A client that receives a push with an archive id calls `POST /v1/app/notifications/ack {ids}` (best effort): `shown_at`. «Shown» means *the app got it*, not that the user saw it (a push suppressed because the conversation is on screen counts). `GET /v1/internal/status` has `delivery`: per app, `sent`, `shown`, `shown_rate`, `median_s`, `p90_s` over 7 days. This is the data for deciding whether ntfy alone is enough or a second channel (FCM) is worth it; before then, `shown_rate` below 1 over a few weeks on a phone with the app installed means pushes are being lost or delayed. Apps older than this change do not ack: their rows count as not shown.

### 775.6 The morning briefing

Unchanged and already true: the briefing is written as a message of the «ERI Agenda» conversation (listed in ERI Chat) and its notification opens that conversation (§769). Checked, not changed.

### 775.7 Tests and what is verified

`brain-assist/tests/test_notify_delivery.py` (dedup, digest slots and quiet hours with Europe/Paris times, replaceable settings, dismiss through the real routes, ack and stats), `test_notify_owner.py` (check-in → Task); Kotlin: `PushTest` (check-in and dismiss parsing, ack and answer endpoints), `CheckinNotificationTest` (Robolectric: the two buttons are broadcasts to our receiver). Not verified: a real phone (buttons, the dismiss from another device, the digest at 09:30), ntfy delivering a data push to a sleeping phone (Doze), APNs.
