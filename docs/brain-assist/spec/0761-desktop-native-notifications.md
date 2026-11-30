## 761. Desktop apps: native notifications and the Dock badge (2026-11-29, branch `feat/desktop-native-notify`)

ERI Chat, Brain, Note and Task (§289) are web pages in a shell, with the window closed (the app is in the tray) they heard nothing. They now
notify like the phone's apps do, with the same rule as SPEC §751: **read means gone**.

### 761.1 How the app listens (and why it is not the phone's push)

The phone receives UnifiedPush through the installation's ntfy. That route is closed to a desktop: ntfy is `deny-all` (reading a topic needs an
account), and registering an endpoint needs an app token (`/v1/app/push/register` is not reachable with a web session). Handing every desktop a ntfy
reader account would be a new secret to distribute. Instead `src-tauri/src/notifier.rs` asks the **notification archive** («Notifiche», the list the
phone's apps show) every `notify_poll_seconds` (default 30, clamped 10..600, backoff to 5 min on errors, slow and quiet without a session):
`GET /assist/v1/app/notifications?unread=true&limit=50&all_spaces=true` with the web view's session cookies (§208). It runs in its own thread, so it
works with every window hidden. Cost: a notification arrives within the interval, not instantly. An upgrade path, not built: push `notify` frames on
the device channel (§673) so no polling is needed.

nginx: the allowlist gains `app/notifications`, `app/notifications/read-all` and `app/notifications/<id>/read`. Deleting a row, the unread-count
route and everything else stay unreachable from a browser (`assist-allowlist.test.mjs`). The identity is the one every chat request has (oauth2-proxy
e-mail, vouched by `X-Brain-Proxy-Secret`); a row of another person is a 404 as before.

### 761.2 What the person sees

- **macOS**: a real notification (`UNUserNotificationCenter`, `mac_notify.rs`) with the category `ERI_OPEN` and an **Open** action. Banner or «Open»
  brings the app forward on the page of the link (`brain://chat/<id>` -> `/chat.html?c=<id>`, `brain://code/<s>` -> `/chat.html?code=<s>`,
  tasks/notes -> `/?tab=task|note`, anything else the main page; ids are validated, the result is always a path of the server's own origin) and marks
  that row read on the server. The system asks for permission on first use; refused = no banners, the badge still works.
- **Dock badge** = the server's unread count (`Window::set_badge_count`), also the tray tooltip. It **falls** when rows are read anywhere (the
  Notifiche section, the phone, «Mark all notifications as read» in the tray and the Account menu): the next poll drops them from the list, their
  notifications are **removed** from the notification centre and the number follows (`Tracker::plan`: `remove` = posted rows that are no longer unread).
- Rules of the plan: a row notifies once; at launch only rows from the last 15 minutes notify (older ones count in the badge); at most 5 banners per
  poll (a long absence becomes the badge); nothing is posted while a window of the app is visible and focused (still counted).
- **Windows/Linux**: a plain toast through `tauri-plugin-notification` (no «Open» action, no click handling), badge only where `set_badge_count`
  exists (Linux launchers); Windows shows the number in the tray tooltip. Not verified.

### 761.3 Configuration (no secrets)

`config.json`: `"notifications": true` (default) and `"notify_poll_seconds": 0` (0 = 30). There is no address or topic to enter: the server is the one
already configured, the credential is the web session. Nothing is stored by this feature besides these two settings.

### 761.4 Tests and what is verified

Verified 2026-11-29 on the Mac M3 (macOS, arm64): `cargo test` 99 tests green, including 8 for the notifier (answer parsing, badge = server count and
falling, once-only, old rows at launch, flood cap and front window, link mapping and rejection of odd links, interval clamp/backoff), which also
compiles `mac_notify.rs`; `mem0-dashboard/tests/assist-allowlist.test.mjs` green.

**Not verified:** the app was not launched: the permission prompt, a banner, the «Open» action and a click, removal from the notification centre and
the Dock badge are untested on a real GUI session (ad-hoc signed apps can have notification permission reset on update); the real HTTP loop against a
server (cookie header, redirect to the login wall = «no session»); the badge on a hidden-only app; Windows and Linux builds and toasts; whether the
badge needs «Badge app icon» to be allowed in System Settings > Notifications.
