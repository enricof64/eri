# iOS App Store submission checklist (ERI apps)

What is ready in the repository, what the account holder enters in App Store Connect, and what must be verified on a Mac.
Scope: the six apps that have an iOS target in `apps/brain-ios/generate-xcodeproj.rb`: **ERI Brain, ERI Chat, ERI Note, ERI Task,
ERI Files, ERI Finance**. ERI Mail, ERI Phone and ERI Messaggi have **no iOS target**: nothing to submit for them.
Signing, profiles, certificates and the upload stay outside the repository ([testflight.md](../../dev/testflight.md),
[apple-ids-needed.md](../../dev/apple-ids-needed.md), the `testflight*` GitHub environments).

The static part of this list is enforced by `scripts/ios-appstore-lint.py` (checks workflow, Gates job, with
`tests/test_ios_appstore_lint.py`): plists parse, privacy manifest, usage strings against the APIs the code uses (both ways),
ATS, background modes, export-compliance key, en/it strings, store-metadata limits. Run it before touching a plist or a listing.

## 1. What the apps are, for the reviewer

Every app is a **client of a server the person runs** (self-hosted). It has no cloud of its own, no account with the developer,
no advertising, no tracking, no in-app purchase. Guideline 4.2 (minimum functionality) and 2.1 (a working demo) are answered by:

| App | Reviewer path from the first screen |
|---|---|
| ERI Files, ERI Finance | **Built-in demo** ("Try the demo"): invented data, no server, nothing stored or sent. |
| ERI Brain, Chat, Note, Task | **Demo server**: type the server address and paste the demo token on the first screen (fields "Server" and "Token", button "Connect"). The server is set up as in [demo-server.md](../../dev/demo-server.md) (do not duplicate it here). |

For the demo server give the reviewer a **reusable device token**, not a one-time pairing code or a QR: a reviewer cannot scan a QR
on the review device, may use two devices, and the app is resubmitted several times. The token is created for the demo person only,
shown in the review notes, and rotated after each review. Keep it out of the repository. The demo server must offer **no social
login** (see 4.8 below): token only. Notes template in section 8.

## 2. Info.plist, ATS, entitlements, background modes

Effective keys per app (generator `INFOPLIST_KEY_*` + `<App>/Info.plist`), enforced by the lint:

| App | Microphone | Camera | Location (when in use) | Face ID | Local network | Background modes | Push |
|---|---|---|---|---|---|---|---|
| Brain | yes | yes (QR pairing) | yes | yes | yes | audio, remote-notification | yes |
| Chat | yes | yes (photo, QR) | yes | yes | yes | audio, remote-notification | yes |
| Note | yes (dictation) | yes (QR) | no | no | yes | remote-notification | yes |
| Task | yes (dictation) | yes (QR) | no | no | yes | remote-notification | yes |
| Files | no | yes (QR) | no | no | yes | none | no |
| Finance | no | yes (QR) | no | yes (app lock) | yes | none | no |

- **Every key has a purpose text in English and Italian** (`<App>/{en,it}.lproj/InfoPlist.strings`). The lint fails on a key the code
  does not use (5.1.1), on an API used without its key, on a missing translation and on placeholder or "beta" wording.
- **No contacts, photo-library, calendar, Bluetooth, tracking or speech-recognition keys**: nothing in the apps needs them
  (photos are chosen with the system picker, which needs no permission).
- **ATS.** No `NSAllowsArbitraryLoads` anywhere. Each app sets only `NSAllowsLocalNetworking`: the person's server may be a name on
  the home network or a VPN, which can only be reached over plain `http`; `ServerUrlPolicy` (shared code) refuses `http` to any other
  host. A server on the internet must use `https`.
- **Background audio** (Brain, Chat) exists for the voice conversation that keeps running when the phone is locked or another app is
  in front (AVAudioSession `playAndRecord`, voice-chat mode). Guideline 2.5.4: say so in the review notes; if a reviewer finds
  the voice conversation does not continue in the background, this key must go (**verify on a device**, section 9).
  `remote-notification`: a silent push wakes the app to dismiss a read notification (not a capability: no portal change).
- **Entitlements** are generated and minimal: `aps-environment` + time-sensitive notifications (apps with push), the shared Keychain
  group, the App Group for the Chat/Note/Task share and widget extensions. No Associated Domains, no HealthKit, no iCloud, no Sign in
  with Apple. Custom URL schemes: `brain://`, `eri-chat://`, `eri-note://`, `eri-task://` (invitation and shortcut links; a link asks
  the person to confirm the server host before anything is contacted). There are no universal links.
- **Export compliance.** `ITSAppUsesNonExemptEncryption = false` in every app and the Notification Service Extension: the only
  cryptography is HTTPS/TLS of the OS (URLSession), the Keychain, request signing for the person's own server (HMAC) and local
  authentication. That is the exempt category (standard encryption used for authentication and secure transport). Answer App Store
  Connect's question the same way if it still asks; no annual self-classification report is needed for an exempt app, and
  no French declaration is needed for the same reason.

## 3. Privacy manifest and the nutrition label

`apps/brain-ios/Shared/PrivacyInfo.xcprivacy` is one file added as a resource to **every bundle that ships code** (apps, Notification
Service, Share and Widget extensions) by the generator. It declares: tracking `false`, no tracking domains, collected data types empty,
and the four required-reason API categories the apps and the Kotlin/Native runtime use: UserDefaults (`CA92.1`, `1C8F.1`), file
timestamp (`C617.1`), system boot time (`35F9.1`), disk space (`E174.1`). The lint rejects an unknown reason code, a duplicate category
and a category the code visibly uses but the manifest omits. The Release-binary check (`testflight.sh check`, section 9) is the second
half: it lists the API symbols really linked.

**Stance, written once.** "Collect" in App Store terms means data leaves the device to the developer or to third parties. In ERI every
byte the apps send goes to **the server the person (or their administrator) runs**, which the developer cannot see. So the manifest
lists no collected types and every label below answers **"Data Not Collected"**. If Apple objects that a self-hosted server is still "off
device", the fallback answer is the table below with *Linked to the user*, *not used for tracking*, *purpose: App Functionality*, and the
manifest gets the matching `NSPrivacyCollectedDataTypes` entries; the two must always agree.

What each app sends to the person's own server (the fallback table, derived from the code):

| Data | Brain | Chat | Note | Task | Files | Finance |
|---|---|---|---|---|---|---|
| User content: messages, photos, files, notes, tasks | yes | yes | yes | yes | yes | no |
| Audio (voice, dictation) | yes | yes | yes | yes | no | no |
| Precise/coarse location (only when asked) | yes | yes | no | no | no | no |
| Financial info (read only, from the server) | no | no | no | no | no | yes |
| Identifiers: device push token, profile name | yes | yes | yes | yes | no | no |
| Diagnostics / usage analytics | no | no | no | no | no | no |

Guideline 5.1.2(i) (disclose sharing personal data with third-party AI): the app itself shares nothing with a third party. The *server*
may call a cloud model if its administrator configured one; the apps then show which model answers. Mention this in the review notes.

## 4. Review guidelines that need an answer

- **4.8 Login services / Sign in with Apple.** Not required: the apps do not offer Google, Facebook, X or similar social login. They sign
  in with the person's own server: a pasted device token, an invitation QR/link, or the server's own identity provider ("Sign in with
  <your server's provider>", provider chosen by the administrator, never hard-coded in the app). That is "your own account system",
  an exemption of 4.8. Risk to control: a **demo server must not list a third-party provider**; token only.
- **5.1.1(v) Account deletion.** The apps cannot create an account: accounts are created by the server administrator. What the person
  can do in the app: **Log out** (the server is asked to revoke this device's token, the token leaves the Keychain, the person chooses
  whether local copies are deleted), and **Delete them and log out** for unsynced local data. Erasing the *server-side* data is done by the
  administrator ([retention-and-erasure.md](../../privacy/retention-and-erasure.md): `POST /v1/admin/erase`). The review notes say this in
  one paragraph. If App Review still asks for in-app deletion, the decision is to add a "Request deletion" entry that opens the
  server's dashboard page: that needs a server endpoint, so it is not done here.
- **5.1.1(i) Privacy policy and 1.5 support.** The apps show *Privacy policy* and *Support* links on the first screen and in the account
  (Files: About) page. Both URLs live in one object, `LegalLinks` (`core/designsystem`), and default to the repository's
  `docs/legal/PRIVACY.md` and issue tracker. **Before submission, replace them with the project's own pages** and enter the same two
  URLs in App Store Connect.
- **2.1 / 4.2.** A reviewer must be able to see the app work: section 1. If the demo server is down on the review day the app is rejected;
  schedule the review when it is up and keep it up for a week.
- **2.5.2.** Nothing downloads or runs code on the phone. ERI Code (in Chat) sends instructions to the person's server and shows its output.
- **1.2 (user-generated content).** No user-to-user messaging in these six apps.
- **Wording.** No "beta", "TestFlight", "coming soon" or placeholder text in the app or the listing (checked in the plists, the
  metadata files and by `scripts/word-guard.py`).

## 5. Age rating (App Store Connect questionnaire)

Answer from what the apps do, not from the model that the server happens to run: no violence, sexual content, gambling, contests,
medical or horror themes of their own; no unrestricted web browsing inside the app; no user-to-user communication; Chat and Brain
**generate text with an AI model chosen by the server's owner**. Apple's questionnaire changed in 2025 and now asks about
AI/chatbot features and about content controls: answer yes to the AI chat question for Chat and Brain, and expect a rating of 12+/13+
for them; the other four are expected at 4+. **Read each question in the form shown and re-check this paragraph before submitting.**

## 6. Screenshots

- Apps run on iPhone and iPad (`TARGETED_DEVICE_FAMILY = 1,2`; a phone-layout app is a centred column on an iPad, ERI Brain and ERI Task use their wide layouts): App Store Connect also asks for the **13-inch iPad** set (2064 x 2752 px, portrait), taken on an iPad simulator with the same fixtures.
- Required: the **6.9-inch iPhone** set, 1320 x 2868 (or 1290 x 2796) px, portrait, 1 to 10 images. The smaller sizes are scaled from it. (Apple
  revises these sizes: re-check in App Store Connect.)
- Content: invented data only. Chat/Brain/Note/Task use the debug fixture (`-eriDevFixture YES`), Files and Finance the built-in demo
  (`-eriDevDemo YES`). Nothing from a real server, no real names, no debug banner.
- Capture, on the Mac, on a booted 6.9-inch simulator with a **Debug** simulator build:

```
scripts/ios-appstore-shots.sh <brain|chat|note|task|files|finance> <udid> <out-dir> [path/to/"ERI App.app"]
LANG_CODE=it LOCALE=it_IT scripts/ios-appstore-shots.sh chat <udid> out/it    # Italian set
LANG_CODE=fr LOCALE=fr_FR scripts/ios-appstore-shots.sh chat <udid> out/fr    # French set
```

  The script fixes the status bar (9:41, full battery), launches each state with its launch arguments and writes
  `<app>-<n>-<state>.png`. For more states of Chat see `scripts/ios-chat-shots.sh`; for taps and the keyboard see
  `apps/brain-ios/scripts/ui-qa/`. Look at every image before uploading.

## 7. Metadata and numbering

- Listings: `docs/release/app-review/metadata/<app>/{en,it,fr}.md`: Name, Subtitle, Promotional text, Description, Keywords,
  What's new. Generic copy, no competitor names. The lint checks the App Store limits (name and subtitle 30, promotional text 170,
  keywords 100 without spaces, description 4000) and that the name equals the app's display name. First line of every description
  says that a server is needed.
- Also fill in App Store Connect: category (Productivity; Finance for ERI Finance), support URL, privacy policy URL, marketing URL
  (optional), copyright, contact for the reviewer, sign-in information (section 8), price (free), availability.
- **Marketing version** (`CFBundleShortVersionString`): one source, `apps/brain-ios/VERSION` (X.Y.Z), the same number as the Android
  release of the moment, written by the release workflow from the tag `ios-<app>-vX.Y.Z`. A new App Store version needs a number
  higher than the last *approved* one.
- **Build number** (`CFBundleVersion`): minutes since 2026-01-01 UTC, set by `testflight.sh` on the command line, identical for the app
  and its extensions, always increasing; App Store Connect needs it unique per marketing version. Never reuse one.
- The generator's `CURRENT_PROJECT_VERSION = 1` is only the default of a local build.

## 8. App Review notes (template; fill the bracketed parts in App Store Connect, never in the repository)

> ERI is a self-hosted personal assistant: this app is a client of a server that its user runs. It has no account with us, no ads and no
> tracking; all data goes to the user's own server.
> **How to try it:** [ERI Files and ERI Finance: tap "Try the demo" on the first screen, no server needed.] [Brain, Chat, Note, Task: on the
> first screen enter Server `[demo server URL]` and Token `[demo token]`, then tap Connect.] The demo server holds invented data only.
> **Accounts:** the app cannot create accounts; they are created by the server's administrator. "Log out" revokes this device's token on the
> server and removes it from the phone; deleting server-side data is done by the administrator (guideline 5.1.1(v)).
> **Sign in with Apple (4.8):** not offered because the app does not use third-party social login; the demo uses a token.
> **Permissions:** microphone (voice and dictation), camera (QR pairing, photos in Chat), location when asked (weather, nearby places),
> Face ID (confirming sensitive actions / app lock), local network (a server on the home network). **Background audio** keeps a voice
> conversation going when the screen locks. **AI:** answers come from the model the server's owner configured; the app sends nothing
> to any other third party.

## 9. What Enrico must verify on the Mac, and do in App Store Connect

On the Mac (the Mac is often unreachable; nothing above depends on it):

1. A Release archive of each of the six apps builds and `testflight.sh <app> check` passes: privacy manifest present in the app **and each
   extension**, no linked framework that needs a usage string the app lacks, the required-reason symbols listed match the manifest.
2. Xcode and SDK are at the minimum Apple currently requires for uploads (Apple raises it every spring; the banner shows in App Store
   Connect when an upload is refused).
3. A 1024 x 1024 px app icon without transparency or rounded corners in each app's asset catalog; the launch screen is plain.
4. Voice conversation in Brain and Chat keeps running with the screen locked (otherwise remove `audio` from `UIBackgroundModes`).
5. Sign out in each app against the demo server: the token stops working afterwards (the server answers 401 to it) and the first screen
   comes back with the Privacy policy and Support links visible.
6. ERI Files: sign-out and "Exit the demo" work (both were missing before this checklist).
7. Face ID prompt text, Italian and English, reads correctly on a device (Brain, Chat, Finance).
8. Capture the screenshots (section 6) in en, it and fr.

In App Store Connect (account holder):

1. Create the six app records with the bundle ids in [apple-ids-needed.md](../../dev/apple-ids-needed.md) (`.files.ios` and `.finance.ios`
   are not in that table yet: create their App IDs, profiles named after the bundle id, and the `nse` ones where push is on).
2. Paste the listings from `metadata/`, upload screenshots, set category, age rating (section 5), price, availability.
3. Set the **privacy policy URL**, **support URL** and the real values of `LegalLinks`, and answer the **App Privacy** questions as in
   section 3 for every app; set the export-compliance answer as in section 2 if asked.
4. Fill **App Review Information**: contact, the demo server URL and the reusable demo token, and the notes of section 8.
5. Prepare the demo server ([demo-server.md](../../dev/demo-server.md)): public https address, invented data, token only, egress off,
   a spending cap on its model key; keep it up for the whole review.
6. Choose the build uploaded by `ios-testflight.yml` (release, not a debug build), submit one app first (ERI Files or Finance: the
   built-in demo makes it the safest first review), then the rest.
