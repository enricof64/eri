## 622. ERI Brain for iOS: `BrainShell` draws the shared `ShellFrame` (2026-11-26, branch `refactor/brain-step5-ios-shell`)

The plan of 605.5, done. iOS' `Main` drew its own bar, its own `when` over the tabs and its own keyboard rule; it now gives `ShellFrame` of `:core:brainshell` (the frame Android's ERI Brain draws since SPEC 562) its four slots and lets it do the rest. About 90 lines out of `BrainShell.kt`, none of Android's behaviour touched.

### 622.1 What changed
- **State** (`ShellMap`): the router of iOS (`ShellRouter`: `TODAY/AGENDA/CHAT/MEMORIES/MORE`, `MoreSection`) and the frame's `ShellState` (`OGGI/AGENDA/ERI/MEMORIE/ALTRO`, `AppSection`) map both ways; the router keeps the links (`brain://…`, the one-shot chat requests, the pairing), `ShellRouter.frameMoved` makes it follow the frame. Any move of the frame leaves Settings.
- **Settings** is no `AppSection`: `ShellFrame` has a `contentOverride` slot that replaces what the destination shows, the bar staying; iOS puts the back row and Settings there. Android passes nothing.
- **Keyboard and insets**: `barVisible` (iOS: `!imeVisible`) hides the bar and gives the content the whole height; `platformInsets` is iOS' way with the system insets (the content under the safe area top and sides, the insets the bar covers consumed so nothing pads twice, the ERI tab pads itself as the chat always did). `topBarStart` / `topBarEnd`: Oggi's top bar lines up with iOS' cards (4 / 0 dp). Every default is what Android had: its shots did not move (622.3).
- **Slots**: `today` = `TodayScreen` with the frame's top bar, `eri` = `ChatFull` / `ChatRoot`, `section` = Agenda, Memorie and `SectionContent` with the same `SectionScreens` as before, `more` = iOS' `MoreScreen`. The voice overlay stays outside the frame.
- `ShellMapTest` (commonTest): every tab and every section of «Altro» goes there and back, the moves of the frame become the router's moves, any move leaves Settings.

### 622.2 Differences, on purpose
1. A change of tab fades and slides a little (the frame's `AnimatedContent`); iOS had none.
2. The bar and the back row are Android's code: same look (it already drew the same bar), the accessibility labels of the orb are Android's («Open ERI», «Talk to ERI»).
3. The iOS app is iPhone-only: the rail of a wide window and Oggi + ERI side by side come with the frame and are not seen (an iPad runs the phone layout).

### 622.3 Checked
- Android: `BrainParityTest` and `LifeParityTest` (the real `HomeScreen`, which goes through `ShellFrame`) on `3673b614` and on this branch: 160 PNG, 155 byte-identical; the 5 that differ are the clock-dependent ones (`agenda-week` ×4, `notifications-approvals-light-en`).
- Docker: `:core:brainshell:testDebugUnitTest`, klibs `compileKotlinIosSimulatorArm64` / `IosArm64`, `compileTestKotlinIosSimulatorArm64`, `:app-ios-brain` both targets, `:androidApp:compileDebugKotlin`.
- On the Mac (iPhone 17, iOS 26.5 simulator, the dev fixture, **real taps** through the XCUITest harness of `scripts/ui-qa`): `:core:brainshell:iosSimulatorArm64Test`, link, `xcodebuild`; the five bar slots, the avatar and the «Settings» tile, a section of «Altro» (Notifiche) and its back arrow to where it was opened from (Oggi), a link (`brain://profiles`, `brain://notifications`, `brain://eri`); with the keyboard up in the chat composer and in Memorie's search the bar is gone and the composer sits above the keyboard.

### 622.4 Not checked
- Lint of this branch (CI), landscape and the Dynamic Type sizes, VoiceOver on the new bar, the voice overlay over the frame, a real server (the fixture only), the rail (no iPad layout in the app), Task / Work in the shell (not offered on iOS).
