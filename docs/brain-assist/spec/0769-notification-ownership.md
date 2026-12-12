## 769. Notifications: one owner app per event, one exit, private lock screen (2026-11-30, branch `feat/notify-ownership`)

Phase 1 of the notification plan (the owner's decisions of 2026-11-30). Before this, *which app shows an event* was a guess from the deep link, three senders bypassed `notify()` (so their pushes were not archived and, with iOS on, not delivered through the common channels), and Android showed every text in full on the lock screen. This section changes those three things and nothing else: no new queue, no read-sync, no digest (phase 2, §768 when it exists).

Supersedes the routing paragraphs of §26.1/§26.2 (`target_app` from the link; server-action approvals in Second Brain) and refines §460.4's «devices of the app the notification belongs to».

### 769.1 One owner per event

`brain-assist/assist/notify_owner.py` decides, first hit wins:

1. an explicit `app` (`notify(..., app=)` or `payload.app`);
2. category `approval` → **ERI Chat**, whoever asked (server actions `ops`, MCP tools, ERI Code, WhatsApp-originated). `NOTIFY_APPROVALS_APP=brain` puts them back. The approval flow keeps its token rule (§26.2): if no Chat phone is registered with an approver token, the request goes to Second Brain instead (`_approver_app`), because Chat's «Approva» would get a 403. The outcome (`approval_result`) uses the app stored on the request, so it replaces the notification the request created;
3. the source table `OWNER_BY_SOURCE` (exact name, else `<prefix>:*`): Chat for `chat_turn`, `eri-code`, `code`, `follow_up`, `timer`, `chat_feedback`, `self_review`, `code_task`; Notes for `note-reminder`; Tasks for `tasks:shared`; Second Brain for the day-to-day (`calls`, `job:compleanni`, `proactive:*`, `push:*`, `job:*`, …). A row can say `link`: the owner is where the content lives. **The briefing (`job:briefing`) and the newsletter (`job:news`) are `link`**: both are written into a chat (the «ERI Agenda» and «ERI News» conversations) and the notification carries `brain://chat/<id>`, so they open in ERI Chat, where they are read. If the chat could not be written the link is `brain://today` / `brain://news` and Second Brain shows the text;
4. no row (a sender that does not exist yet): the old guess from the link (`brain://chat/`, `brain://code/` → Chat, `brain://notes` → Note, `brain://tasks` → Task), else Second Brain. A test collects every `source="…"` in the server code and fails when one has no row, so this is for tomorrow's senders only. `notify.STATS["owner"]` counts how each notification was resolved (`explicit`, `category`, `source`, `link`, `default`).

**Fallback when the owner app has no registration** (unchanged): the push goes to Second Brain, the outcome says `app_fallback: true`. Note and Task have no registrations today; removing the fallback would lose notifications. Dropping it for non-critical events is a later decision.

`NOTIFY_OWNERSHIP=legacy` restores the pre-§769 behaviour for routing and for approvals (no deploy of code needed, only the env and a restart).

### 769.2 One exit

Everything that is pushed to a person leaves from `notify.py`:

- `notify()` for what a person reads: archived (so it shows in «Notifiche»), UnifiedPush + Web Push + APNs, WhatsApp by category. New: the optional `fallback=False` (do not try the other channel when the chosen one fails) and the pass-through of `checkin` (the Sì/Rimanda data of a check-in);
- `send_data()` for silent data pushes (`type: refresh` of the ERI Brain widget and of ERI Note): not archived, no banner, UnifiedPush only, one `device_id`, no fallback to another app.

Moved in: **check-ins** (`source=checkin`, app Brain — ERI Task since §775, `fallback=False`; each nudge is its own archive row), **shared lists** (`source=tasks:shared`, app Task, `fallback=False`; the sender no longer writes the archive row itself), **widget and note refresh** (`send_data`). `push.send_push` is called only from `notify.py` (and from `push.py`'s own `/test` route); a test enforces it. `apns.safe_send` is no longer used.

What this does **not** do: the refreshes are still not sent to iOS (a silent APNs push for the widget needs a background-push entitlement the apps do not have); no delivery queue and no idempotency key (phase 2).

### 769.3 Lock screen

Default: **generic on the lock screen, full once unlocked**. On Android the four apps that show server pushes (Brain, Chat, Note, Task) mark the notification `VISIBILITY_PRIVATE` and attach a *public version* (the app name and «New notification» / «Approval needed», it/en/fr) — Android's own mechanism, as for the verification code of ERI Message (§752). The public version carries no title, text or button and keeps the tap target. `core/push/LockScreen.kt` is the one place; `AppNotifications.postLocked` is its entry point.

The server controls it: `NOTIFY_LOCKSCREEN=full` adds `lock: "public"` to every push (the apps show the text in full on the lock screen, as before §769); the default sends nothing and the apps keep the notification private. A **work space** notification never carries `lock: "public"`. A **timer** (`source=timer`) always does: it is a bell, not a secret. An older app ignores the field and keeps its old behaviour. A per-person preference can replace the env default later without a client change.

**What the app cannot decide:** on a phone set to «Show all notification content» on the lock screen, Android shows the full version whatever the app asks; the public version appears only when the user's own setting hides sensitive content. This is Android's rule and it is documented in `docs/operate/notifications.md`. iOS: unchanged here — APNs already sends the short title/body (§460.4) and the system's «Show Previews: When Unlocked» is what delivers «full only when unlocked»; a server-side generic text would hide it after unlocking too, so it stays opt-in per device (`preview:false`).

### 769.5 ERI Message: the tap opens the room

The notification's tap carries `room_id` (one constant, `LaunchTarget.EXTRA_ROOM_ID`). `MainActivity.consumeLaunchIntent` reads it on a cold start and on a re-delivered intent (`singleTop`); `MessaggiApp` opens that room once the person is signed in and the room is synced, and never sets an id that is not known. A tap on a locked phone does not show the room: Android asks for the unlock first, and the lock-screen text stays the private one (§769.3). There is no ERI Message on iOS, so nothing to mirror there. Test: `MessaggiNotifierTest.notificationRoomExtraIsTheKeyTheLaunchRouterReads` and `LaunchTargetTest`.

### 769.4 Tests and what is verified

`brain-assist/tests/test_notify_owner.py` (the table, the source coverage, the one-exit guard, check-in, `send_data`, the lock field) and the updated `test_notify_routing.py`, `test_tasks_shared.py` (the shared-list event is archived exactly once); Kotlin: `PushTest` (the `lock` field) and `ChatLockScreenTest` (Robolectric: private + generic public version without the text, full when asked, approval line). They fail on the code before §769.

Not verified: a real phone's lock screen (the three Android lock-screen settings), a real push through ntfy after the table change, APNs on an iPhone (never done), whether Chat's token is an approver in production (decides whether MCP/server approvals actually reach Chat or fall back to Second Brain), the Android Auto path.
