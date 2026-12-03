## 832. Invitation notifications and their deep links (2026-12-02, branch `invite-deeplink`)

A person invited to a shared chat folder (§805) or to a work project (§812) got a push whose
link was `brain://chat/folder/<id>` for ERI Chat. The invitation is still pending, so the
invitee cannot read the folder yet: the clients parsed the link as the conversation named
`folder` and showed `history.not_found`. A tap on an invitation must land where the person can
ACCEPT or DECLINE: the Projects area of ERI Chat, on the pending invitations. Decided here:
the link per notification kind, the app that owns it, the web equivalent. Not done on purpose:
a pending-invitations block inside ERI Brain (Accept / Decline stay in ERI Chat, Brain hands over).

### 832.1 Notification → deep link → destination

All the shared-folder notifications are addressed to ERI Chat (`app="chat"`, `notify_owner`),
which owns the Projects area and the Accept / Decline cards. A person who only has ERI Brain
registered gets the push there (the app fallback of `push.send_push` and APNs is always on) and
ERI Brain hands the link to ERI Chat; without ERI Chat it opens the notification in the archive.

| Source | Sent to | Deep link | Android / iOS ERI Chat | Web (Web Push) |
|---|---|---|---|---|
| `shared_folder:invite` (chat folder and work project) | the invitee | `brain://projects/invites?folder=<id>` | Projects area, invitations at the top, the folder's card in view | `/chat.html?projects=invites&folder=<id>` |
| `shared_folder:answer` (accepted, declined, left) | the owner / inviter | `brain://projects?folder=<id>` | Projects area, that folder's page when the person is a member | `/chat.html?projects=1&folder=<id>` |
| `shared_folder:message` | the other members | `brain://chat/folder/<id>` (unchanged) | same as the answer: the folder's page (the link used to be read as a conversation named `folder`) | `/chat.html?projects=1&folder=<id>` |

`<id>` is the history project id (the same for a chat folder and for a work project's folder),
checked as `[A-Za-z0-9_-]{1,64}` everywhere it is read; only ids travel in a link.

`shared_folder:invite` is sent with `fallback=True`: an invitation must not be lost, so when no
push device took it the notification may go to the other channel (WhatsApp, text only). Messages
and answers keep `fallback=False`. (`fallback` is the CHANNEL fallback of `notify.notify`; the
fallback of the APP is `push.send_push`, always on.)

### 832.2 What the clients do

- `BrainRoute.Projects(folderId, invites)` parses `brain://projects[/invites][?folder=]` (and the
  Italian hosts) and `brain://chat/folder/<id>`, which is no longer a `Chat("folder")`.
- ERI Chat (Android): `MainActivity` → `ChatHome` opens the Projects page. With a member's folder
  (and not `invites`) it opens that folder. With a folder the person is not a member of it checks the
  pending invitations: waiting = the card is on the list; answered or withdrawn = the neutral
  line «This invitation was already answered or is no longer available.», never an error.
  The Projects tile of the drawer carries the count of pending invitations. The notification's
  tap target accepts the link (`ChatNotifier`, manifest host `projects`).
- ERI Chat (iOS): the tapped push link (`PushLinkInbox`) asks the panel (`ChatHost.requestProjects`);
  `ProjectsArea` opens the folder or shows the same neutral line, on its list (no count on the iOS tile). NOT verified on a device (no Mac).
- ERI Brain (Android): the route is handed to ERI Chat (`ChatHandoff.openProjects`). iOS ERI Brain
  has no destination for it and opens «Oggi», as for every unknown link.
- Web chat: `chat.html?projects=invites&folder=` opens the Projects page; the invitations block
  (it existed) is highlighted on that folder; the Projects entry shows the count. `push-sw.js`
  still only accepts a same-origin `/chat.html` link.
- The «not found» text of a chat opened by a link says that it may not be available to the person yet
  (check the pending invitations in Projects).

### 832.3 Tests and what is verified

`brain-assist/tests/test_shared_folders.py` (link per kind, the invite `fallback`, `app`),
`tests/test_webpush.py` (`web_link`), `core/network` `ProjectLinksTest` (the parser),
`mem0-dashboard/tests/shared-folders.test.mjs` and `webpush.test.mjs` (link parsing, service
worker). Not verified without a device: the tap on iOS and on the phone's lock screen.
