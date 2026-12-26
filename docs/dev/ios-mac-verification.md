# iOS on the Mac: one session for the four apps

**In breve (italiano).** Quattro app iOS (ERI Chat, Task, Note, Brain) sono scritte; il 2026-11-16 tutte e quattro hanno compilato, linkato e girato sul simulatore (sezione 11). Sul server (Linux) sono verificati
i test JVM, `compileCommonMainKotlinMetadata` e la compilazione Kotlin fino al klib per iOS (`compileKotlinIosSimulatorArm64`) di tutti
i moduli; mancano link, test su simulatore, tutto lo Swift e i progetti Xcode. Una sessione sul Mac: `scripts/ios-verify-all.sh` fa tutto in ordine
Chat (il controllo, funzionava) → Task → Note → Brain, si ferma al primo comando che fallisce e lo stampa; tutto
l'output finisce in `build/ios-verify/verify-<ora>.log`: in caso di errore mandare quel file. L'account Apple gratuito
ammette 3 app per dispositivo: **lasciare fuori ERI Chat dal telefono** (Brain contiene già la scheda chat); nel
simulatore non c'è limite, quindi provarle tutte e quattro lì. I progetti Xcode di Task/Note/Brain si generano sul Mac
e non si committano (gli ID sono casuali: ogni esecuzione riscrive tutto).

This is the single checklist for the first Mac session. Everything below the Italian summary is English.

## 0. What is and is not known

Verified on Linux (Gradle in a container, JDK 17, Android SDK): the JVM unit tests of every shared module; the Android builds;
`compileCommonMainKotlinMetadata` of every common module (compiles `commonMain` against the common API only; it already
caught `putIfAbsent`, `WindowInsets.isImeVisible` and the deprecated `String(CharArray)`); and, which is more than the
earlier SPEC sections claimed, **`compileKotlinIosSimulatorArm64` and `compileIosMainKotlinMetadata` of the four `app-ios-*`
modules and of `:core:sync`, `:core:store`, `:core:notes`, `:core:tasks`, `:core:today`, `:core:brainshell`, `:core:chatui`,
`:core:onboarding`, `:core:network`, `:core:designsystem`** (Kotlin type-checks iOS code against the platform libraries and
writes the klib on Linux; it found a missing `timeIntervalSince1970` import in the Note app). So the Kotlin of `iosMain`
(Keychain, UserDefaults, `NSURL`, `NSDate`, QR scan) compiles. **Not verified**: linking the frameworks, the
`iosSimulatorArm64Test` runs (the tasks are SKIPPED on Linux), every Swift file, the Kotlin/Native runtime behaviour
(regexes, `kotlinx-datetime`), and anything that runs. The generator was run (and `ruby -c` checked) on the server in a
`ruby:3.3` container with `xcodeproj` 1.28.1, so its API calls work; whether Xcode accepts the projects is not known.

| App | Gradle module / framework | Bundle id | SPEC |
|-----|---------------------------|-----------|------|
| ERI Chat  | `:app-ios-chat` / `ERIChatShared`   | `io.github.enricof64.eri.chat.ios`  | 207, 212 |
| ERI Task  | `:app-ios-task` / `ERITaskShared`   | `io.github.enricof64.eri.tasks.ios` | 231 |
| ERI Note  | `:app-ios-note` / `ERINoteShared`   | `io.github.enricof64.eri.notes.ios` | 236 (PR old PR 322) |
| ERI Brain | `:app-ios-brain` / `ERIBrainShared` | `io.github.enricof64.eri.brain.ios` | 230 |

## 1. Prerequisites

Xcode with the iOS Simulator runtime, JDK 17 or newer (`JAVA_HOME` or `~/toolchains/jdk`, see
`apps/brain-ios/scripts/build-kotlin.sh`), an Android SDK (Gradle needs it to configure the project, `ANDROID_HOME` or
`~/toolchains/android-sdk`), Ruby with `gem install xcodeproj` (it also ships with CocoaPods). Apple Silicon only: the
Kotlin frameworks have an arm64 simulator slice. `git pull` on `main` first.

## 2. The fast way

```bash
scripts/ios-verify-all.sh                                   # all four, in order, log in build/ios-verify/
ONLY="chat" scripts/ios-verify-all.sh                       # just the control
ERI_DEV_SERVER=https://<server> ERI_DEV_TOKEN=<token> scripts/ios-verify-all.sh   # also launches Task (it has no fixture)
```

It runs, per app: the Kotlin/Native tests of its shared modules, the framework link, the generator (not for Chat), `xcodebuild`
for the simulator with `CODE_SIGNING_ALLOWED=NO`, `simctl install/launch` with the fixture arguments, and a screenshot in
`build/ios-verify/<App>.png`. It stops at the first failing command and prints it as `FAILED (exit N): <command>`.

## 3. Order and exact commands (what the script does, by hand)

From `apps/brain-android`; `UDID` is a booted iPhone simulator (`xcrun simctl list devices available`).

**Order: Chat first.** It is the one that worked before, so a failure there is the toolchain, not new code. Then Task
(the smallest new engine, no fixture, needs a server), Note, Brain (the widest: onboarding, camera, App Intents).

0. Shared base: `./gradlew :core:sync:iosSimulatorArm64Test :core:store:iosSimulatorArm64Test`
1. **Chat**: `./gradlew :app-ios-chat:linkDebugFrameworkIosSimulatorArm64`, then
   `xcodebuild -project apps/brain-ios/ERIChat.xcodeproj -scheme ERIChat -sdk iphonesimulator -destination "platform=iOS Simulator,id=$UDID" CODE_SIGNING_ALLOWED=NO build`,
   then `xcrun simctl launch $UDID io.github.enricof64.eri.chat.ios -eriDevFixture YES -eriDevOpenChat fx-long`.
   ERI Chat's `.xcodeproj` is the committed one: **do not regenerate it** (the generator would rewrite it wholesale, see 7).
2. **Task**: `./gradlew :core:tasks:iosSimulatorArm64Test :app-ios-task:linkDebugFrameworkIosSimulatorArm64`;
   `ruby apps/brain-ios/generate-xcodeproj.rb ERITask`; `xcodebuild ... -project apps/brain-ios/ERITask.xcodeproj -scheme ERITask ...`;
   `xcrun simctl launch $UDID io.github.enricof64.eri.tasks.ios -eriDevServer https://<server> -eriDevToken <token>`.
3. **Note**: `./gradlew :core:notes:iosSimulatorArm64Test :app-ios-note:linkDebugFrameworkIosSimulatorArm64`;
   `ruby apps/brain-ios/generate-xcodeproj.rb ERINote`; xcodebuild as above;
   `xcrun simctl launch $UDID io.github.enricof64.eri.notes.ios -eriDevFixture YES -eriDevOpen "Weekend trip"`
   (also `-eriDevSearch gro`, `-eriDevNewText "text"`, or `-eriDevServer/-eriDevToken` for the real server).
4. **Brain**: `./gradlew :core:today:iosSimulatorArm64Test :core:brainshell:iosSimulatorArm64Test :app-ios-brain:linkDebugFrameworkIosSimulatorArm64`;
   `ruby apps/brain-ios/generate-xcodeproj.rb ERIBrain`; xcodebuild as above;
   `xcrun simctl launch $UDID io.github.enricof64.eri.brain.ios -eriDevServer <url> -eriDevToken <token> -eriDevFixture YES` (the fixture alone shows only onboarding: see section 11);
   deep links: `xcrun simctl openurl $UDID 'brain://today'`, `brain://eri`, `brain://profiles`,
   `'brain://add-profile?server=<url>&pair=<code>'`.

`generate-xcodeproj.rb` with no argument generates all four; with names, only those. `ERI_SHORTCUTS=0` leaves Brain's
`AppShortcuts.swift` out of the target (use it if that file is what breaks the build: see 6). Each app runs one
`build-kotlin.sh :<module>` in its "Compile Kotlin" build phase (`embedAndSignAppleFrameworkForXcode`).

## 4. What to look at on screen

**Chat** (control): the orb, the list, streaming of the fixture chat, long Markdown (`fx-long`) scrolls and wraps, Geist
font, no crash on keyboard open. Same as it looked before this session; anything different is a regression of the shared code.

**Task** (SPEC 231.4): strings follow the device language (en/it, weekday and month chips); Geist font; the quick-add bar
rides above the keyboard and respects the home indicator; the check circle ticks/unticks and strikes the title; a
recurring task moves to its next date instead of closing; the editor autosaves (type a title, kill the app after a second,
relaunch); airplane mode, add a task, the "offline" line, back online, "synced" and the task is on the server (and in the
Android app); edit the title on one device and the due date on the other, both survive; two profiles give two files in
`Application Support/ERITask`, each with the backup-exclusion attribute (`xattr -l`, `com.apple.MobileBackup`).
Without launch arguments the app shows the "no server" screen: there is no onboarding in Task on iOS.

**Note** (SPEC 236): the list with search (type a prefix: `gro` finds "Groceries"), folder and favourite chips, cards with
preview and age; the editor with title, block body and the format pill (bold, headings, code, bullets, checklist; the
pill must stay above the keyboard); favourite, delete with confirmation; the conflict banner; the save state and the sync
line; the fixture runs the real sync engine against an in-memory server. Also: Dynamic Type, VoiceOver on the list, a
hardware keyboard.

**Brain** (SPEC 230.3): the Today header (date, greeting, chips); tick a task and watch it reach the server (and revert
with the server stopped); pull to refresh; tap the brief (lands in the chat tab on that conversation); the three tabs and
the bottom bar while the keyboard is up; Settings (account, change token, add profile); pairing by `brain://add-profile`
(the simulator has no camera: the QR scanner and the camera permission text need a real phone); the OIDC sheet;
foreground refresh (background the app for more than five minutes and return: Today reloads); dark mode, a small phone
(safe areas), the Italian locale. App Shortcuts: the Shortcuts app lists "Talk to ERI" and "Today in ERI"; run both.

## 5. Failures: capture them in one file

The script already writes everything to `build/ios-verify/verify-<time>.log`. By hand:

```bash
mkdir -p build/ios-verify
{ cd apps/brain-android && ./gradlew --console=plain <tasks> ; } 2>&1 | tee -a build/ios-verify/errors.txt
xcodebuild ... 2>&1 | tee -a build/ios-verify/errors.txt
xcrun simctl spawn $UDID log show --last 2m --predicate 'process BEGINSWITH "ERI"' >> build/ios-verify/errors.txt   # a crash at launch
```

First error only: Kotlin prints `e: file:///...:line:col message`; grep `^e: ` and `error:` (Swift/Xcode). One failing
module usually hides the rest, so fix in order and rerun with `ONLY="<app>"`. Do not "fix" by editing generated projects.

## 6. Suspected first-compile problems (from the SPEC sections)

- **Kotlin/Native, all new modules**: `kotlinx-datetime` on native (`Instant.parse` with an offset, `TimeZone.currentSystemDefault()`, `Europe/Rome` rules in `DuesTest`); Compose resources on iOS (en/it); the common regexes of `NoteDoc` and `MarkdownLite` (lookbehind on Kotlin/Native); `-lsqlite3` (the generator adds it to Task, Note and Brain; a link error mentioning `sqlite3_*` means it is missing).
- **iosMain of Task/Note/Brain, compiled to klib on Linux but never linked**: these now compile to klibs, so what is left is the link and the runtime: the backup-exclusion attribute really set on the file (`xattr -l`), the Keychain on a simulator without a signed team, `NSDateFormatter` output for conflict titles (Note), an exported name that Swift does not see.
- **Compose on iOS (Brain)**: `PullToRefreshBox`, `LifecycleResumeEffect` (does `ComposeUIViewController` deliver ON_RESUME on foreground?), `NavigationBar(windowInsets = ...)`, `WindowInsets.ime`; the multiplatform `viewModel()` is not published for iOS, the shell uses `remember`.
- **Swift**: `AppShortcuts.swift` (App Intents; `openAppWhenRun` may warn as deprecated on the newest SDK, it should not break the build; it calls `MainViewControllerKt.handleBrainLink(url:)` and needs the Kotlin framework to export that name exactly); `ERIBrainApp.swift` `.onOpenURL`; `ERITaskApp.swift`/`ERINoteApp.swift` against the framework's generated header (a Kotlin top-level function `MainViewController()` appears as `MainViewControllerKt.MainViewController()`).
- **Generated project**: `Info.plist` merge with `GENERATE_INFOPLIST_FILE` (the camera and microphone keys are build settings, the URL scheme `brain` and ATS come from the file); signing on a free team (pick the Personal Team once per project; App Intents need no entitlement, to be confirmed).
- **Two apps, one Gradle**: `build-kotlin.sh` runs Gradle inside Xcode's build phase; with the Gradle daemon busy from the script, run the app builds one at a time.

## 7. Generated projects and ERI Chat's committed one

The generator assigns random object ids, so every run rewrites the whole `project.pbxproj` (checked on the server:
two consecutive runs differ in every id). Therefore: only `ERIChat.xcodeproj` stays committed (the one that already worked),
the other three are generated on the Mac and **not committed**. If you ran the generator with no argument, discard the
ERI Chat diff: `git checkout -- apps/brain-ios/ERIChat.xcodeproj`. This supersedes SPEC §231.4 step 4 («ERITask.xcodeproj is new: commit it»): do not commit generated projects.

## 8. Free Apple account: three apps per device

A free (Personal Team) account may have 3 apps with distinct App IDs installed on one device at a time (and signing
expires after 7 days). There are four apps, so one stays off the phone. **Recommendation: leave ERI Chat off.**
Reasons: ERI Brain contains the chat (its middle tab is the same `ChatRoot` of `:core:chatui`), so no function is lost on the
phone; ERI Chat is the control, and the simulator has no such limit, so it is tested there first; Task and Note are
standalone engines with their own local database that only exist as separate apps; Brain is the least certain and the most
valuable to try on real hardware (QR camera, App Shortcuts, the Action button). Deleting an app from the phone frees its slot
after a short while; a week-old signature is re-signed by running from Xcode again.

## 9. Known unverified (do not be surprised)

Everything iOS-compiled; all Swift; the generated projects in Xcode; real device runs, sync against the real server,
hardware keyboard, VoiceOver and Dynamic Type, keyboard avoidance of Note's format pill and Task's quick-add bar;
the Brain `/v1/agenda/widget` to `/v1/app/tasks/<id>` id match; the QR scanner and OIDC (`ASWebAuthenticationSession`); push
(pull-first design only); no onboarding screen in Chat/Task/Note (they need the launch arguments or an existing profile);
whether the App Intents/Shortcuts work with a free account; Android is untouched by all of this and stays covered by CI.

## 10. Generator self-check without a Mac (works on any Docker host)

Syntax check and a real run of `generate-xcodeproj.rb` in a throwaway container (what was done on the server; it proves the
Ruby and the `xcodeproj` calls, not that Xcode accepts the result), then clean up:

```bash
docker run --rm -v "$PWD:/w" -w /w ruby:3.3 sh -c \
  'ruby -c apps/brain-ios/generate-xcodeproj.rb && gem install xcodeproj -N >/dev/null && ruby apps/brain-ios/generate-xcodeproj.rb'
git checkout -- apps/brain-ios/ERIChat.xcodeproj && rm -rf apps/brain-ios/ERI{Note,Task,Brain}.xcodeproj   # discard the output
```

It should print `wrote .../ERIChat.xcodeproj`, `ERINote`, `ERITask`, `ERIBrain`. `ruby apps/brain-ios/generate-xcodeproj.rb bogus` must exit with `unknown app(s): bogus`.

## 11. What really happened in the first Mac session

Mac: Apple Silicon, macOS 26.5, Xcode 26.6, simulator iPhone 17 Pro (iOS 26.3), `xcodeproj` gem 1.24.0 (already there). Run on `main` at
the commit of old PR 322, nothing had to be changed in any source file: **all four apps compiled, linked and launched at the first attempt**.

| App | Gradle tests (Kotlin/Native, simulator) | Link | `xcodebuild` | Launch |
|-----|-----------------------------------------|------|--------------|--------|
| Chat  | sync 4, store 23 (shared base), all green | ok | ok (committed project) | fixture chat `fx-long`: header, Markdown, list, code block, table, quote, composer |
| Task  | tasks 49 green | ok | ok (generated) | `-eriDevServer http://127.0.0.1:9 -eriDevToken x`: «Today» with the Today/Upcoming/Inbox/Done chips, «Offline: changes are saved and will sync later», empty state |
| Note  | notes 56 green | ok | ok (generated) | `-eriDevFixture YES`: 4 notes, search, chips, star, «Synced», «New note»; `-eriDevOpen "Weekend trip"`: editor with heading, checklist (one ticked, struck), format pill above the bottom edge |
| Brain | today 17, brainshell 10 green | ok | ok (generated) | without a profile: onboarding screen; with `-eriDevServer` (local fake) + `-eriDevFixture`: Today and tab bar, en/it, light/dark |

Corrections to the checklist above:

- **Brain's `-eriDevFixture YES` alone is not enough.** It only swaps the chat tab for the scripted fake backend; the profile still comes from
  `-eriDevServer/-eriDevToken` (no profile = the onboarding screen, as seen). Task has no fixture at all. Working launch for Brain without the real server:
  a throwaway local fake (a 40-line Python `http.server` on `127.0.0.1:8999` answering `GET /v1/agenda/widget`, `/v1/me`, `POST /v1/app/pair` with synthetic data), then
  `xcrun simctl launch $UDID io.github.enricof64.eri.brain.ios -eriDevServer http://127.0.0.1:8999 -eriDevToken x -eriDevFixture YES`.
  Seen with it: Today (date, greeting «Dev», weather/events/tasks/overdue chips, Morning brief, Agenda, To do today with overdue label), tab bar Today/ERI/Settings,
  one `GET /v1/agenda/widget` reaching the fake; with `-AppleLanguages "(it)" -AppleLocale it_IT` and `simctl ui $UDID appearance dark` everything switches
  to Italian (Oggi, Buongiorno, In ritardo, Impostazioni) and to a correct dark theme.
- **Italian hard-coded in onboarding (not fixed, Android has it too):** `core/onboarding/.../OnboardingScreen.kt` uses literal Italian strings
  («Nome del profilo», «Collega», «Scansiona un QR», «Solo LAN o Tailscale»), so on an English device the first-run screen is half English, half Italian.
- `simctl openurl brain://...` makes iOS show an «Open in "ERI Brain"?» dialog that must be tapped by hand: from a script the deep link is therefore
  not delivered (the script's `openurl` step exits 0 anyway). Not exercised: the ERI and Settings tabs, App Shortcuts, pairing, taps of any kind (the simulator cannot be tapped from ssh: `osascript` UI scripting hangs on the accessibility prompt).
- On a machine where the shell has no `JAVA_HOME`, `/usr/libexec/java_home` finds nothing: export `JAVA_HOME=~/toolchains/jdk/Contents/Home` and `ANDROID_HOME=~/toolchains/android-sdk` (`build-kotlin.sh` already does it for Xcode's phase, not for a manual `./gradlew`).
- An orphan Gradle daemon (13 h old) was running: `./gradlew --stop` in `apps/brain-android` before starting.
- Over ssh run Gradle/xcodebuild with `nohup ... > log &` and poll the log: Gradle took 26-55 s warm, `xcodebuild` 1-2 min per app.
- Test counts come from `build/test-results/iosSimulatorArm64Test/*.xml`.

Cosmetic things seen, not fixed: in Chat the Markdown table breaks words mid-word in narrow columns («Memor/y», «mediu/m»);
Task's sync line and Note's card meta use the monospace font. Not verified (needs a real phone or a server): everything under «Task», «Brain» in section 4 that
involves taps, keyboard, sync, camera, Keychain on a device, App Shortcuts, OIDC.

## ERI Chat parity (2026-11-16)

What changed: onboarding screen when there is no profile (en/it), tables that no longer break words, search in the chat list, copy under an answer.
New launch argument: `-eriDevSearch <text>` (with `-eriDevFixture YES`). Fixture chats: `fx-long` (two tables), `fx-trip`, `fx-bills`.
On the phone look at: the first launch (onboarding, QR scan asks for the camera, token ends in the Keychain), the list's search field and the keyboard,
a long answer with a table (sideways scroll), the copy button. Not there yet: see `docs/design/2026-11-16-ios-parity-chat.md`.

## 13. ERI Brain parity step 2 (2026-11-16)

The shell now has Android's five-slot bar (Oggi, Agenda, orb ERI, Memorie, Altro with the unread badge), the «Altro» grid, Oggi's top bar (orb, bell, avatar) and the screens Notifiche, Memorie, Agenda, Diario (SPEC 243).
New debug-only launch arguments: `-eriDevTab today|agenda|eri|memories|more|notifications|journal|settings`, and `-eriDevFixture YES` also scripts the sections with invented data. Taps cannot be sent from ssh: screenshots were taken per tab with
`xcrun simctl launch $UDID io.github.enricof64.eri.brain.ios -eriDevServer http://127.0.0.1:<port> -eriDevToken x -eriDevFixture YES -eriDevTab more` (a local fake answering `/v1/agenda/widget` and `/v1/me`).
Seen on the simulator (iPhone 17 Pro, en and it, light and dark; JVM and `iosSimulatorArm64Test` green): the bar with the orb and halo raised above it, badge 3 on Altro and on the bell, top bar, «Il tuo Brain» tiles, notifications list with unread dots, agenda grouped by day, Settings under Altro with its back arrow (a little extra space under the arrow, cosmetic), the chat history list above the bar. Not seen: taps and the orb long-press (ssh cannot tap), the Memorie and Diario screens with data (screenshots taken but not inspected), an open conversation with the composer above the bar, the keyboard hiding the bar, the conic-fill seam on a large orb. On the phone, check those, pull-to-refresh, and the bar over the home indicator. Known limits: holding the orb only opens Chat (no voice hook on iOS yet); notification dates are UTC days.

## 12. ERI Note: the Android look (SPEC 241, `docs/design/2026-11-16-ios-parity-note.md`)

New debug-only launch arguments (with `-eriDevFixture YES`): `-eriDevDrawer YES` (folders drawer open), `-eriDevPreview YES` with `-eriDevOpen "Weekend trip"` (rendered Preview), `-eriDevScreen trash|settings`, `-eriDevOpen "Meeting notes (conflict)"` (conflict banner). The fixture now has six server notes, a local conflict copy and a fake trash.
Checked on the iPhone 17 Pro simulator (iOS 26.5), en and it: list with period groups and card chips, drawer, editor chrome, conflict banner, Preview, trash, settings; the grey `##` in the editor is the same as on Android (shared `MarkdownLite`).
On the phone look at: tap-only things the simulator could not exercise from ssh (the ⋮ menu, share sheet, folder dialog, Empty trash, text size and theme switches), the keyboard over the format pill, and dates in your language («2 ore fa», «ott»).

## 13. ERI Task: parity with Android, steps 1-3 (2026-11-16)

What changed: natural-language quick add in common code (`NaturalQuickAdd`, Italian and English) with live chips, search, header with
progress, empty states, the editor (date picker, time, repeat, reminder, labels), the shared first-run onboarding. Plan and gap table:
`docs/design/2026-11-16-ios-parity-task.md`.

New debug-only launch arguments for Task: `-eriDevFixture YES` (invented tasks, throwaway database, no server, no sync; `KEEP` instead of `YES` keeps an existing database, to test persistence across a kill),
`-eriDevView inbox|upcoming|list:home|completed`, `-eriDevSearch <text>`, `-eriDevDraft "<quick add text>"`, `-eriDevOpen "<task title>"`
(fixture titles: `Water the plants` has a custom repeat, `Call the dentist` has a time, a label and a reminder).

Seen: the parser works on Kotlin/Native (`NaturalQuickAddTest` 10/10 on the simulator; «venerdì alle 18 #home !alta ogni mese» gives the five chips),
the editor, search, Italian. Gotcha: on a cold simulator the first render of the onboarding screen stays blank for 20-40 s (Metal shader
compile, thousands of `Metal Compiling Shader` log lines): wait before concluding the app is broken.

On the phone: type «call Anna tomorrow at 6pm !high #home» and check the chips, send, open the task and see date, time, priority,
list; tick a recurring task; search; airplane mode; QR pairing (camera text added to the Task target). Not verified: the date picker dialog,
taps of any kind, sync against a real server, the keyboard over the quick-add card.

Two more gotchas for Task: a `-eriDevFixture` run leaves a persisted «Dev» profile in UserDefaults, so a later launch without arguments shows the
fixture tasks with «Sync error: no_token» instead of the onboarding (uninstall the app before testing first run); and verify a UI change with a fresh
`simctl terminate` + `launch` after every build (a screenshot of a still-running old process looked like the old UI once). One launch (a fixture run
after the onboarding build) found the process gone with no crash report under `DiagnosticReports` («ERI Task»): unexplained, a relaunch was fine.

## 14. Brain and Note: fixes from the simulator QA (2026-11-16)

Brain: with the keyboard up in the embedded chat the composer is now above it (the shell no longer consumes the IME inset); Today's loading and
error states have the same side margin as the loaded list; errors are short localized sentences by class (offline, timeout, auth, server) and UI
calls give up after 15 s instead of 90; the Morning brief card opens the chat when the server sends no conversation id. «0 events left» next to an
event in Agenda was a test artefact: the QA fake server sent `start_ts=1, end_ts=2` (already over, so hidden and not counted), and `-eriDevFixture`
feeds the Agenda tab from a different fake than Today. Note: dark-theme Preview text is readable, the editor header says «now» instead of «in 0
seconds», and the search box keeps its own caret (typed slowly «gro» came out «rog» on the simulator: the ViewModel no longer writes a stale query back, and `BrainSearchField` holds its own `TextFieldValue`).
`apps/brain-ios/scripts/ui-qa/` has a small XCUITest harness (taps, software keyboard, screenshots) used for these checks.
On the phone: open the Brain chat and type (composer above the keyboard, header stays); switch the server off and open Today (short message, Try again);
type fast in the Note search box and in a note, open Preview in the dark theme.


## ERI Chat, wave 2 (2026-11-16)

What changed: the email composer card (SPEC §281: `hello.cards`, `done.mail_card`, Send with the 10 s Undo window, Help me write, new-recipient warnings) in the shared chat; the microphone button now opens a hands-free voice conversation (`IosChatVoice` over `VoiceChatSession`, `NSMicrophoneUsageDescription` added); Sources chips; list actions (pin, rename, archive, delete); Copy / Regenerate / Share under the newest answer; failures are short localised sentences, never the raw text.
New launch argument (debug): `-eriDevMailState draft|sending|sent` with `-eriDevFixture YES -eriDevOpenChat fx-mail` (invented people; nothing is ever sent; the `sending` window does not run out). In the fixture the microphone button only shows the «allow the microphone» notice.
Look at on the phone: the card inside an answer (edit, Send, Undo), the mic permission prompt and a real spoken turn, the share sheet, the ⋮ menu of a chat row. NOT done: a real send against a live mailbox, read aloud, model picker, attachments, project folders, ERI Code sessions.

## ERI Brain, wave 2 (2026-11-16): Agenda views, Notifications, Today, Altro, theme, hold-the-orb

What changed (SPEC 266, 267): Agenda Day/Week/Month with the event detail; Notifications with filter chips, day groups and category pills; Today counts the whole day
(«N events today») and shows weather, notifications, net worth, health and journal cards; «Altro» has Health, Finance, Contacts, Wiki, Calls, Documents, System besides
Notifications, Journal, Settings; a theme selector in Settings; **long-press (450 ms) on the orb opens the in-app voice conversation**.

New dev launch tabs (with `-eriDevFixture YES` plus `-eriDevServer http://127.0.0.1:<port> -eriDevToken x` against the local fake): `-eriDevTab agenda-week|agenda-month|health|finance|contacts|wiki|calls|files|system`.
`-eriDevFixture` now also feeds Today. Deep links: `apps/brain-ios/scripts/ui-qa/deeplinks.txt` (new `openurl` and `expect` commands of the XCUITest harness).

On the phone, look at: the week grid (overlapping events side by side, red line at the current time), the month cells, the chips hiding a calendar, Notifications filters,
the Today cards under the tasks, Settings > Theme, and **the voice overlay: hold the orb, accept the microphone dialog, talk** (never run on a device yet: the simulator has no microphone).

## ERI Note, wave 2: the editor tools (SPEC 272, ERI Note only)

What changed: the format pill is Android's (bold, headings, bullet, checklist, **image, drawing, dictation, ERI orb**), the overflow menu has
«Ask ERI», Settings has the ERI switch, drawings open in a sketch sheet. New debug launch arguments: `-eriDevEri YES` (open the Ask ERI
popup), `-eriDevCanned YES` (photo and mic buttons use canned data, fixture only; the fixture server serves a sunset PNG and the note
«Ideas» has one). Verified on the simulator with the XCUITest harness (own project, `drag` command added locally):
pill above the software keyboard, Share sheet (was broken: fixed), Move to folder dialog, Trash restore / delete forever / empty
confirmations, drawer, Italian light settings, accessibility-extra-large text, a drawn two-colour sketch saved and shown with «Edit».
On the phone look at: the photo picker (the simulator library is empty), the real microphone (permission prompt, then dictation text),
Apple Pencil pressure in the sketch, and the New folder dialog «Create» (the tap test was inconclusive).

## ERI Chat: Settings, archive, trash, move to project (SPEC 382)

On the simulator with the fixture: `-eriDevFixture YES -eriDevPage settings|archived|trash` opens each page at launch; or from the list, `⋮`
next to «New chat». Look at: the three menu items; **Archived** (one chat, «Unarchive» puts it back in the list); **Trash** (two chats, «N days left»,
Restore, Delete forever and Empty trash both ask first); **Settings** (default model and thinking level are drop-downs, the thinking switch
saves at once, «More settings on the web» opens Safari at `<server>/?settings=chat`); a chat's `⋮` → **Move to project** (the dialog lists the
fixture's projects, «No project» takes it out). With a real server and profile (no fixture): the account card shows name, server, token prefix
and status; **Log out** (the last profile returns to the onboarding), **Switch** with two profiles, **Change token**. Check the drop-down menus and dialogs in dark mode and in Italian, and a failed save (airplane mode: the value
goes back and the line under it says what failed). Not covered by Linux checks: all of the above, and that the web link opens the right page.

## ERI Chat iOS: edit, branches, quoted reply (SPEC 381)

What changed: «Edit» under a sent question (text into the field, banner, send creates a branch), the «‹ 2/3 ›» switcher under regenerated or edited messages, quoted reply (Reply action, swipe right, chip above the field, quote at the top of a bubble, tap goes to the original), and a one-line notice above the composer when a branch switch or a regenerate fails. New debug chat: `-eriDevFixture YES -eriDevOpenChat fx-branches`.
Look at on the simulator and the phone: the swipe against the list scroll and against the table of `fx-long` (a wide table must still scroll sideways), the haptic tick at the threshold, Edit then Cancel (field emptied), Edit then Send (the old question and what followed disappear, the new answer streams), the switcher in the fixture chat, a reply chip in en and it, Dynamic Type at the largest sizes (the action row), VoiceOver reading the quote and the arrows. NOT verified on Linux: all of the above (only compile and the controller tests).

## 12. ERI Chat: the states to look at (SPEC 679, 700, 710)

`scripts/ios-chat-shots.sh <udid> <out-dir> [app-path]` runs on the Mac and takes one simulator screenshot per state of ERI Chat
(the fixture, no server): the list with its filters and search, an open chat with tables and sources, the mail card, the grouped
and the single approval, a branch chat, a question card, a new chat, a chat sent from the launch arguments (streaming), a photo
pick and a dictation (canned), focus mode, the offline copy and the queue of a message written without a connection, the source
sheet, the work-chat dialog, trash and settings. It never captures the Mac's screen. Run it after any change to the chat host or
the shared pane and compare with the screenshots of the previous run.
