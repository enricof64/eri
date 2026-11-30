# ERI Writing Tools, level 2: the native Mac app

A menu-bar app (no Dock icon) with a global shortcut. Select text anywhere, press **Ctrl+Option+Cmd+W**
(or use menu bar > Transform selection, or right-click > Services > ERI Writing Tools): a panel opens with
action chips (Fix spelling, Rewrite, More formal, Shorter, Friendlier, Summarize, To English, To Italian), a
spinner while the model thinks, a **Before / After preview with the changed words highlighted**, and
Accept / Reject / Retry. Accept pastes the result into the app you came from and restores your clipboard.
Esc rejects. It uses the same API as level 1 (`POST /v1/text/transform`, SPEC section 797) and the same
Keychain item (`eri-writing-tools`), so a token saved for `eri-text` works here and the reverse.

## Why a separate Swift app and not the Tauri project

The Tauri apps (ERI Chat, Brain, Note, Task) are web UIs in a window. This tool needs a menu-bar agent, a global
hotkey, a non-activating floating panel that keeps the original app frontmost, `NSServices`, `CGEvent` key
posting, the Accessibility permission and Keychain items: all of it AppKit. In Tauri each would be a Rust plugin
around the same AppKit calls, and the bundle would carry a web runtime for one small panel. A SwiftPM package is
about 1 MB, builds in seconds, has real unit tests, and its own signing identity stays the same Developer ID.
Cost: a second release path. It uses its own tag, `writing-tools-v*` (NOT `desktop-v*`: the Tauri update feed
`latest.json` must not announce this app), and the same Apple secrets as `desktop-release.yml`.

## Language

The interface follows the system language (English or Italian) through String Catalogs
(`Localizable.xcstrings` in each target). Documentation stays in English. To add a language, add its column to both catalogs.

## Layout

- `Sources/WritingToolsCore`: no UI. `TransformClient` (server, then the offline fallback to an
  OpenAI-compatible server on `127.0.0.1:8181` with the SAME prompt, `Prompts.swift` is generated from the server code
  and a test keeps them equal), `WordDiff`, `TokenStore` (Keychain). Unit-tested (`swift test`).
- `Sources/ERIWritingTools`: AppKit/SwiftUI: menu bar, hotkey (Carbon, no permission), selection bridge
  (Cmd+C / Cmd+V via CGEvent with clipboard save and restore), panel, settings.
- `scripts/package.sh`: build (universal arm64 + x86_64), `Info.plist` (`LSUIElement`, `NSServices`), sign, notarize.

## Build, test, run

```sh
cd apps/eri-desktop/writing-tools/app
swift test                                   # core: client, fallback, diff
swift build && .build/debug/ERIWritingTools --demo   # --demo: the panel with synthetic text, no network
scripts/package.sh build                     # build/ERI Writing Tools.app, universal
```

The heavy build takes `~/eri-dev/.heavy.lock` (the script waits for it). Settings (menu bar > Settings): server
address, token (Keychain), local fallback server and model name, and a button to the Accessibility pane.

## Permissions

- **Accessibility** (System Settings > Privacy & Security > Accessibility): needed to copy the selection with
  Cmd+C and to paste the result with Cmd+V. Without it: the Services route still gives the app the selection (macOS
  hands it over), and Accept leaves the result on the clipboard with a notification.
- No sandbox (CGEvent posting is not allowed in the App Sandbox); hardened runtime on.

## Signing and notarization (same flow as the other Mac apps; nothing here releases)

Secrets already on GitHub for `desktop-release.yml`: `APPLE_CERTIFICATE` (Developer ID Application .p12, base64),
`APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_API_ISSUER`, `APPLE_API_KEY`, `APPLE_API_KEY_CONTENT`.

```sh
ERI_SIGN_IDENTITY="$APPLE_SIGNING_IDENTITY"      # identity already in an unlocked keychain (CI: temp keychain from the .p12)
ERI_ASC_KEY_FILE=/path/AuthKey_XXXX.p8           # APPLE_API_KEY_CONTENT written to a 0600 file
ERI_ASC_KEY_ID="$APPLE_API_KEY"  ERI_ASC_ISSUER="$APPLE_API_ISSUER"
scripts/package.sh all                           # build, codesign --options runtime, notarytool submit --wait, stapler staple
```

Output: `build/ERI-Writing-Tools-<version>.zip` (stapled). To publish: a workflow on tag `writing-tools-v*` can
import the certificate exactly as the `Apple` step of `desktop-release.yml` does, run `package.sh all` and attach
the zip to a GitHub release (not added yet: asked for a go before the first release). Without `ERI_SIGN_IDENTITY`
the app is ad-hoc signed: it runs on the Mac that built it; elsewhere Gatekeeper asks "Open Anyway".
