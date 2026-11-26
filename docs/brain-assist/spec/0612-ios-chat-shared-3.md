## 612. ERI Chat for iOS draws the approval cards of Android (2026-11-26, branch `feat/ios-chat-shared-3`)

Piece 3 of the merge of the two trees of `:core:chatui` (the plan is in `_plans/ios-chat-shared-roadmap-20261126.md`, pieces 1 and 2 are SPEC 610 and 611). The grouped approval card (`GroupedApprovalCard`, SPEC §312) already was one piece of code for both platforms: it was born in the iOS tree and Android has been using it since. What was still double is the **single** card: iOS drew its own `SingleApprovalCard`, Android draws `InlineApprovalCard`. iOS now draws Android's, and the rows under the conversation are the shared `InlineApprovalCard`, `GroupedApproval` and `GroupedApprovalResult`. Android does not change.

### 612.1 What moved
- `approvalItems` (the rows of the list, iOS) hands the controller to the shared cards: `InlineApprovalCard` for a single request, `GroupedApproval` for a group (the read-only list of its members when the host cannot approve), `GroupedApprovalResult` for the result of a decided group.
- The unlock stays in `ChatController`. `rememberUnlockThen` (shared) reads a new `LocalUnlockThen`: when a host provides one, the cards call it instead of building their own `ApprovalGate`. ERI Chat provides `controller.unlockThen`, so «no lock on this phone» and «not unlocked» still land in `ApprovalNoticeLine` (on iOS `rememberToast` does nothing). ONE unlock per approve, none for a deny, as before.
- `ChatController`: `unlockThen`, `decideCard(card, approve, remember)`, `decideGroupNow`, `approvalImage`; `decideApproval` and `decideGroup` (unlock + decide) are now made of them. `ChatBackend.decideApproval` takes `remember` and there is `ChatBackend.approvalImage`, both over the `SectionsApi` calls Android already uses.
- Dev fixture `fx-approval-single`: one request of ERI's browser with the «allow … for this session» line.

### 612.2 Deleted from iOS
`SingleApprovalCard`, the `strings` and `nowMillis` plumbing of `approvalItems`, and the single-card words of `ApprovalStrings` (`cardLabel`, `approveOne`, `denyOne`, `onPhone`, `expiresIn`, `unlockReason`, `cardState`, en + it). The grouped card and its words stay: Android uses them.

### 612.3 Deliberate differences
- iOS gains: the request's agent line, the page picture of ERI's browser with the element outlined, the second approve «allow … for this session», the plain-words outcome with the green / amber / red check and «Technical details» on the card after the decision, the Material look of Android's card (shape, buttons).
- iOS changes: the buttons are Android's («Approve» / «Deny», outlined deny); the countdown is Android's «expires in …» line; the group card takes the device language (`deviceLanguage()`) and no longer the profile's.
- Android: nothing visible; new optional parameters and one `CompositionLocal` with a null default.

### 612.4 Verified
- Linux (`eclipse-temurin:17`): iOS klib compile of `:core:chatui` (main and test), `:app-ios-chat`, `:app-ios-brain`; Android compile of `:app-chat` and `:androidApp`; `:core:chatui:testDebugUnitTest` (two new tests: `unlockThen`, `decideGroupNow`); `i18n-check`, `spec-sections`.
- `recordParityShots` of `:app-chat` and `:androidApp` on the base commit and on this branch: 180 files, identical except the four `brain/notifications-*` ones (they print the clock).
- Mac (Xcode 26.6, simulator iPhone 17 / iOS 26.3): `:core:chatui:iosSimulatorArm64Test`, link of both frameworks, `xcodebuild` of ERI Chat, screenshots (light/dark, en/it) of `fx-approvals` (group card) and the new `fx-approval-single` (single card with «allow … for this session» and a running countdown). The notification-permission alert was kept out of the shots with a Mac-only edit, not in this change.

### 612.5 Not verified
- Taps: Approve / Deny / the session approve, the confirmation sheet of the group, the unlock itself (Face ID / passcode), «Technical details». The simulator was driven by launch arguments only.
- The picture of a browser request and the real `remember` call (no fixture, no server). A card after the decision (outcome line, badge).
- «No lock» on a device without a passcode: covered by a unit test of the controller only.
- ERI Brain's Chat tab: compiled and linked, not run. No device, VoiceOver, Dynamic Type.
