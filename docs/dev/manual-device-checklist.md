[Index](README.md)

# Manual device checklist: 15 checks after every release

Automated tests cannot tell you that a notification button works on a locked phone, that a downloaded
`.dmg` opens, or that a login survives an app switch. This is the list a person runs by hand on real
devices after each release (an Android `v1.0.N`, a desktop `desktop-v*` tag, a TestFlight build). It is
written so that a contributor who is not the owner can run it on their own instance. **About 30 minutes**
for the whole list; each check carries its own time. Stop at the first red one that is a release
blocker and say which.

## Before you start

- A server you can break: your own instance or a test profile, **a test account with invented data**
  (Alice/Bob, `example.com`). Never screenshot or paste real conversations into a bug report.
- Devices: an Android phone, an iPhone, a Mac (Apple silicon), ideally a Windows PC for checks 10-12.
- The build under test installed **over the previous release** on at least one device (check 15 needs
  that), and a clean install on another.
- Server: ERI reachable from the phone (VPN or LAN), a second device on the same account, and for
  check 4 the phone's token listed in `OPS_APPROVER_TOKENS` ([notifications.md](../operate/notifications.md)).
- A feature marked **flag** is off by default: turn it on for the test and say so in your report.

Record each result as `pass`, `fail` or `n/a` (with the reason), the build number, the device and the OS
version. A `fail` needs: the check number, the step, what you saw, what you expected.

## The checks

| # | Check | Time |
|---|---|---|
| 1 | Cold start and first connection | 2 min |
| 2 | Sign-in with the identity provider (Pocket ID) | 2 min |
| 3 | One login for the four iOS apps | 2 min |
| 4 | Notification with buttons: approve from the lock screen | 2 min |
| 5 | Check-in buttons in ERI Task | 1 min |
| 6 | Lock-screen privacy and drawer badges | 2 min |
| 7 | Voice chat | 2 min |
| 8 | Temporary chat keeps nothing | 2 min |
| 9 | Offline: the queue of messages (Android and iOS) | 2 min |
| 10 | Desktop: offline, read-only | 2 min |
| 11 | Desktop: first launch of a downloaded `.dmg` (quarantine) | 3 min |
| 12 | Desktop: automatic update | 3 min |
| 13 | Remote control of a QuERI session (**flag**) | 3 min |
| 14 | Handoff and Spotlight on the Mac (**flag**) | 1 min |
| 15 | Update over the previous Android release | 1 min |

### 1. Cold start and first connection (Android, iOS)
1. Install the build, force-stop it, open it from the launcher.
2. Enter the server address on the first run.

Expected: no crash or blank screen; the first screen appears in a few seconds; the address is accepted
or refused with a readable message; after a second force-stop and reopen the app goes straight to the
signed-in or sign-in screen without asking for the address again.

### 2. Sign-in with Pocket ID (Android, web, desktop)
1. Sign in with the account. Close the app completely and reopen it.
2. Sign out, sign in again.

Expected: the browser sheet opens, returns to the app by itself, and you are signed in; after reopening
you are still signed in; after sign-out nothing from the account is visible (lists are empty, no
conversation flashes). A wrong password stays on the sign-in page with an error, not a loop.

### 3. One login for the four iOS apps (SPEC 770)
1. Sign in to ERI Brain. Open ERI Chat, then Note, then Task.
2. Sign out of one app, open another.

Expected: each app opens offering «use the account already signed in»; one tap and it is in, with no
second browser trip. Nothing signs in silently: an app you signed out of stays signed out until you
choose to sign in. On the simulator or an unsigned build each app keeps its own login: that is `n/a`,
not a failure.

### 4. Notification with buttons: approve from the lock screen
1. Ask ERI for something that needs approval (for example a server action). Lock the phone.
2. Press **Approve** on the notification, without opening the app. Repeat, pressing **Deny**.

Expected: the notification arrives in ERI Chat (approvals live there, SPEC 769), with both buttons; Approve
runs the action, Deny stops it, the notification disappears, and the chat shows the outcome. On
iPhone this needs APNs ([apns-setup.md](../operate/apns-setup.md)); if it is not configured, `n/a`.

### 5. Check-in buttons in ERI Task (SPEC 775)
1. Trigger a check-in (or wait for the next one). Press **Yes** (Sì) on the notification; on another, **Snooze** (Rimanda).

Expected: the app does not open; the answer is recorded (the task is done, or comes back later); the
notification is dismissed on the other devices of the same account as well.

### 6. Lock-screen privacy and drawer badges (SPEC 768, 769)
1. With the phone locked, receive any notification.
2. Unlock, open the conversation that notification was about, go back to the home screen.

Expected: locked, the line is generic («New notification») unless the phone's own setting shows
content; after reading in the app the notification is gone from the drawer and the launcher badge
matches the unread count.

### 7. Voice chat
1. Start a voice chat (Android: the assistant gesture or the mic in ERI Chat; iPhone: the voice chat
   in ERI Chat). Ask a short question, interrupt the answer by speaking, then end the chat.
2. After it ends, open the conversation.

Expected: the first words are heard within a couple of seconds; speaking over the answer stops it; the
spoken turns are in the chat as messages. Hands-free mode (SPEC 713.17) is on this list when it is merged:
then the same check must work with the screen locked and a headset.

### 8. Temporary chat keeps nothing (SPEC 713)
1. ⋮ → «Temporary chat». Write something distinctive. Press back (or End) and confirm.
2. Search for that word in the app, and on the web.

Expected: pressing back asks for confirmation before it throws the chat away; afterwards the word is in
no list, search result, notification or memory. Reopening within five minutes after a connection drop
resumes the same chat; after it ends it does not.

### 9. Offline: the queue of messages (SPEC 767, 392)
1. Airplane mode on. Open a chat, write two messages and press Send.
2. Airplane mode off.

Expected: the banner says messages are sent when the connection is back; the messages stay in the
bubble list as waiting, in order; after reconnecting they are sent once each (no duplicate) and the
answer arrives. On Android a queued message is delivered only while the app is open (SPEC 767: no background send).

### 10. Desktop: offline, read-only (SPEC 765)
1. In the desktop app, open a few chats and a note. Disconnect the network (or stop the server).
2. Quit and reopen the app.

Expected: the app opens the latest conversations and notes marked «Offline, read only»; there is no
send and no edit; when the network returns, the normal pages load again.

### 11. Desktop: first launch of a downloaded `.dmg` (SPEC 762)
1. On a Mac that has never run it, download the `.dmg` **from the release page in a browser** (this sets
   the quarantine flag). Open it, drag the app to Applications, open it from there.
   Do not clear the quarantine flag by hand: the point is to see what a normal person sees.

Expected: a notarized build opens after the standard «downloaded from the Internet» question, no
«damaged» message; an unsigned build (no signing secrets in that release) is blocked by Gatekeeper and
the workaround is right-click → Open: record which of the two you got, an unexpected «damaged» is a
release blocker. The first run asks for the server address (or offers the one of a sibling app).
On Windows, run the `.msi` and note any SmartScreen warning.

### 12. Desktop: automatic update (SPEC 762)
1. Install the **previous** desktop release. Open it and wait (the check runs about 45 seconds after start),
   or use the app menu «Check for Updates…».
2. Choose «Update and restart».

Expected: the new version is offered, never installed without asking; after the restart the version is
the new one and the session is still signed in; with no newer version the menu says «up to date». The
feed is the `desktop-latest` pre-release.

### 13. Remote control of a QuERI session (SPEC 771, **flag**)
1. On a test machine set `CODE_CLI_REMOTE=1` and `CODE_CLI_SYNC=1` on the server, then in a terminal
   `eri remote enable` (type «yes»). Start a session and give it a task that needs an approval.
2. From the phone (ERI Chat) or the web, open that session: send a message, interrupt it, approve and deny,
   change the permission mode.

Expected: only your own devices can see the machine; the session streams; Deny stops the action; the
mode you pick applies. The web and ERI Chat drivers were still open pull requests on 2026-11-30: until they
are merged, mark this `n/a` and check only that the session appears in the machine list.

### 14. Handoff and Spotlight on the Mac (SPEC 766, **flag**)
1. In the desktop app's `config.json` set `"handoff": true` and `"spotlight": true`, restart. Open the chat
   page and look for the Handoff icon on an iPhone on the same iCloud account. Then search the title of a
   conversation in Spotlight and open the result.

Expected: the iPhone offers the chat page and opens it in the browser (the page, not yet the single
conversation); Spotlight finds titles only, never message text, and the result opens the app. Handoff is
delivered only for apps signed with a team: with an unsigned build, mark it `n/a`. The Share extension is not built (SPEC 766).

### 15. Update over the previous Android release
1. With the previous APK installed and signed in, install the new release over it (Obtainium, or the
   APK from the release page).

Expected: the update installs without uninstalling (same signing key); the app opens already signed in,
chats and drafts are intact, and the version shown in settings is the new one.

## Reporting

Paste the table below into the release thread or the pull request. Keep it free of personal data.

```
Build: v1.0.N / desktop-vX.Y.Z    Tester:        Date:
Devices: Android <model/OS>, iPhone <model/OS>, Mac <chip/OS>, Windows <version>
 1 ..  2 ..  3 ..  4 ..  5 ..  6 ..  7 ..  8 ..  9 ..  10 ..  11 ..  12 ..  13 ..  14 ..  15 ..
Failures: <number, step, saw, expected>
```

A red check on 1, 2, 9 or 11 stops the release. For the others, open a pull request or an issue and
carry on.
