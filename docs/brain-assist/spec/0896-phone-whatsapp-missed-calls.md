## 896. ERI Phone: WhatsApp's missed calls in Recenti (2026-12-12, branch `phone-wa-missed`)

WhatsApp calls never reach the system call log, so Recenti and its «Perse» filter did not show them. §189's design note already listed the channel as not wired.

### 896.1 How (Android only, on the phone)

- **Source: WhatsApp's own «missed call» notification**, through Android's notification access (`WaMissedListener`, a `NotificationListenerService`). The wa-bridge on the server was ruled out: it is ERI's own WhatsApp number, not the person's phone, so it never sees their calls.
- **Opt-in twice, off by default**: the switch «Chiamate perse di WhatsApp in Recenti» in Impostazioni, and Android's special access «Notification access», which the switch opens the system page for. Without both, nothing is read and no row appears.
- **What is read**: only notifications whose package is `com.whatsapp` or `com.whatsapp.w4b` (every other one is dropped on the first line, nothing is read from the active list), and only to recognise a missed call. `WaMissed.parse` (shared domain, tested) takes the name, the time and voice-or-video. The line must BE the missed-call phrase (Italian, English, French, Spanish, Portuguese, German) or carry the `missed_call` category: a message that quotes the phrase is not a call. No message text is stored, and nothing is sent to the server.
- **What is kept**: a local list on the phone (`WaMissedStore`), at most 200 rows and 60 days, de-duplicated by package, name and post time.

### 896.2 In Recenti

- A row is a missed call with the name and no number, tagged «WhatsApp» in its metadata line, counted by the «Perse» filter and the tab badge, and deletable like the others (swipe, menu, «delete all»). Rows never merge across names or with the call log (`RecentCall.source`).
- Tapping a WhatsApp row opens WhatsApp (there is no number to dial); the info button does the same.

### 896.3 Not covered (answered and placed calls: see §1008)

- The call log permission is still what lets Recenti show at all: without it the list (WhatsApp rows included) is the permission prompt.
- A WhatsApp call missed while the switch or the access was off is not recovered. The exact wording and category of WhatsApp's notification is matched from its known phrases; a new wording needs a line in `WaMissed`.
- iOS: no equivalent (the system gives no access to another app's notifications).
