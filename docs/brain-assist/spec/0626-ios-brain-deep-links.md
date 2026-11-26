## 626. ERI Brain for iOS: `brain://calls/<id>` and the other links Android handles (2026-11-26, branch `feat/ios-calls-deeplink`)

`brain://calls/<id>` (the «Call saved» notification) opened Android's Chiamate on that call, and iOS's Chiamate on the list: the router (`ShellRouter`) took the route, opened the section and dropped the id. The same hole was there for `brain://notifications/<id>`, `brain://caller?number=…` and `brain://approvals/<id>` (the last two fell through to «Oggi»). No new screen is needed: the shared `CallsScreen` and `NotificationsScreen` (SPEC 603, 604) already read their argument from `SectionNav`, as on Android.

### 626.1 What changed
- **`ShellRouter.onLink`** (`:core:brainshell`): `Calls(id)` sends `SectionNav.openCall(id)` and opens the section; `Notifications(id)` sends `SectionNav.open(Request(NOTIFICHE, notificationId = id))` and opens the section (the screen focuses that notification); `Caller(number)` opens the call list (Android's own fallback when the number is not in the contacts: the phone's call index is Android's); `Approvals(id)` opens the notification archive (on iOS an approval is a card of the archive; Android opens its own screen for one). The `SectionNav` request is sent before the state changes, outside the update, so a retry of the update cannot send it twice.
- The Swift side needed nothing: `ERIBrainApp` already forwards every URL to `handleBrainLink`, and `Info.plist` registers the `brain` scheme.
- `apps/brain-ios/scripts/ui-qa/deeplinks.txt` has `brain://calls/k1` and `brain://notifications/…` steps.

### 626.2 Links Android handles and iOS does not (full list, after this change)
| Link | Android | iOS |
|---|---|---|
| `calls/<id>`, `notifications/<id>`, `caller?number=`, `approvals/<id>` | opens it | **now opens the section** (this SPEC; `caller` opens the list, `approvals` the archive) |
| `tasks` | Task section of ERI Brain | «Oggi»: Task is the app ERI Task on iOS, and there is no way to name it from here |
| `work/<space>/tickets/<id>`, `work/…/projects/<id>` | Lavoro shell | «Oggi»: the Lavoro shell is not in the iOS app |
| `code/<id>` | ERI Chat's «Code» | «Oggi»: it would need a hand-off to the ERI Chat app (a `chat://`-style link that does not exist yet) |
| `eri?turn_id=…` | the ERI tab (turn id ignored) | a new chat (turn id ignored) |

### 626.3 Differences, on purpose
None for Android (the file Android uses, `MainActivity`, is untouched). On iOS the four links above did less before.

### 626.4 Checked
- `ShellRouterTest` (4 new tests, 19 in all) on the JVM and on `iosSimulatorArm64Test` (Mac, M3, Xcode 26.6).
- Simulator (iPhone 17, iOS 26.5, `-eriDevFixture YES`), `deeplinks.txt` through the ui-qa harness, which opens each link from outside the app as `xcrun simctl openurl` does: `brain://calls/k2` shows the detail of the second call («Outgoing call · Saved», «Booked the dentist»), `brain://calls/k1` the first (Alex Rivera), `brain://notifications/n3` the archive, `brain://approvals/ap1` the archive. All `expect` lines pass; looked at by eye.
- `scripts/spec-sections.py`.

### 626.5 Not checked
- A real «Call saved» push on a phone (the fixture has no server; the push path is the same `router.onLink` as a link).
- The «Open in ERI Brain?» dialog was not accepted in the last run (the simulator had already been told to trust the link); `notifications/<id>` focus was seen as the archive on screen, not as a scroll to the row.
