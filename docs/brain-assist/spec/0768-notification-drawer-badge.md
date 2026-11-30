## 768. Read in the app means out of the drawer: launcher badges of ERI Brain and ERI Chat (2026-11-29, branch `fix/notification-badges`)

The owner's phone showed «5» on ERI Brain and «12» on ERI Chat while the apps showed nothing unread. The launcher badge (Samsung One UI)
counts the system notifications still in the drawer, not the app's own unread numbers, and nothing took a notification out when the
thing it announced was read in the app. Cause, per case:

- **Brain**: `NotificationsController.markRead / markAllRead / delete` and `Inbox.refresh` only updated the in-app counter. The
  drawer was never touched (a tap cancels only its own notification; the buttons «Apri», «Annulla» and a read from the list do not).
- **Chat, Code**: the id of a `brain://code/<session>` push was the turn id, so every run of a session stacked a new notification.
- **Chat, conversations**: cleared only when the conversation became the one on screen; read from the list, or on the web, left the
  notification (and the badge) behind. Chat's «unread» is per device (`SeenStore`), the server tracks none.
- **Chat and Brain, approvals**: the outcome of a request (`approval_result`) was an auto-cancel notice that nobody taps, posted even
  with the app on screen and the card already answered: one stale notice per approval.
- Other chat pushes (ticket, task, `brain://today`) have no conversation to read: they stayed for ever.

### 768.1 Rules

- Every notification the apps post for a push is **stamped** (`AppNotifications.stamp`: extras `…notif.key`, `…notif.archive`). Only
  stamped notifications are ever swept; foreground-service, download and call notifications are never touched, and nothing uses
  `cancelAll()`. The pure decision is `NotificationSweep` (`:core:network`, tested in commonTest).
- **Brain**: a row read, marked in bulk or deleted in the app emits `InboxState.resolved` (only after the server took it); Android
  cancels the matching stamped notifications (all of them for «segna tutto come letto», only those posted before the request left).
  `Inbox.refresh` (app start/return, each push) fetches the unread list and cancels the stamped notifications that are not in it
  (nothing unread: all; a partial page or more than one profile: none). Opening the Assist (pill or ERI screen) clears its notification.
- **Chat**: `brain://code/<session>` has one notification per session (`NotificationGate.codeKey`), cleared when the session is opened
  from «Apri». The list of conversations tells the drawer which ones it shows as read (`HistoryViewModel.onListed`), and looking at a
  conversation clears its own (`onSeen`). Notifications about no conversation are cleared when the app opens (`clearGeneral`).
- Approvals: the outcome gets a 10-minute timeout; an `approval_result` with the app on screen only removes the question.
- No explicit groups or summaries exist: Android's automatic summary goes with its last child.

### 768.2 Not done on purpose

- Chat read on another device or on the web does not clear the phone's notifications: the server has no per-conversation read state
  for chats. It would need a silent «dismiss» push when `sendView(cid, visible=true)` arrives; not built here.
- Notifications posted before the update carry no stamp: they are cleared by hand once.
