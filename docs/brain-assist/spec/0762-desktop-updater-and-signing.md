## 762. Desktop apps: automatic updates, Developer ID signing and notarization (2026-11-29, branch `feat/desktop-release-pipeline`)

Two halves of one release pipeline (`.github/workflows/desktop-release.yml`, still only `workflow_dispatch` or a `desktop-v*` tag: nothing runs on a PR).
Both are **secret-driven and degrade quietly**: without the secrets the workflow builds what it built before and prints a warning, it does not fail.

### 762.1 Updater

- `tauri-plugin-updater` + `tauri-plugin-dialog` (`src-tauri/src/updater.rs`). The public key is in `tauri.conf.json` (`plugins.updater.pubkey`; a public key,
  safe in the repo); the private key was generated outside the repository (see 762.5).
- **Feed**: the fixed pre-release `desktop-latest` carries `latest-<product>-<target>-<arch>.json`, e.g. `latest-chat-darwin-aarch64.json`. The app asks
  `https://github.com/enricof64/eri/releases/download/desktop-latest/latest-<product>-{{target}}-{{arch}}.json` (the plugin fills the placeholders). Why not
  `/releases/latest/download/latest.json`: that URL ignores pre-releases, these builds are pre-releases, and the Android `v1.0.N` releases share the repository.
  Why one file per platform: the two OS legs of a product run in parallel and a single merged `latest.json` would race.
- **Workflow**: with `TAURI_SIGNING_PRIVATE_KEY` set, `createUpdaterArtifacts` is switched on by a runtime config overlay (macOS builds `app,dmg`, the `.app` becomes
  `.app.tar.gz`; Windows signs the `.msi` itself), the bundle and its `.sig` go to the tag's release, and `scripts/latest_json.py` (unit-tested:
  `python3 -m unittest` in `apps/eri-desktop/scripts`) writes the manifest which is uploaded to `desktop-latest`. A step refuses a tag that does not match
  `tauri.conf.json`'s version (the feed would otherwise announce a version the bundle is not).
- **App**: a quiet check 45 s after start and daily; a newer version opens the app's own update window (`ui/update.html`: versions, release notes when the feed has them, «Update and restart» / «Later» / «Skip this version» (`skipped_update`), download progress, error with «Try again»; never installs unasked; the same version is not
  offered twice in a run); the app menu has «Check for Updates…» (says «up to date» or why it failed, in the same window). `config.json`: `"auto_update": false` stops the background
  checks. Debug builds never check. The remote pages still have no IPC (neither plugin is in any capability).

### 762.2 Signing and notarization (the Apple Developer account)

macOS legs, only when the secrets exist (names are the ones Tauri v2 reads):

| Secret | Meaning |
|---|---|
| `APPLE_CERTIFICATE` | the «Developer ID Application» certificate with its private key, as a `.p12`, base64 |
| `APPLE_CERTIFICATE_PASSWORD` | the `.p12` export password |
| `APPLE_SIGNING_IDENTITY` | `Developer ID Application: Name (TEAMID)` |
| `APPLE_API_ISSUER`, `APPLE_API_KEY`, `APPLE_API_KEY_CONTENT` | App Store Connect API key for notarization: issuer id, key id, the `.p8` text |

The job creates a throwaway keychain with a random password (masked), imports the certificate, `set-key-partition-list`, puts it first in the search list,
checks the identity is in it, and passes the identity to the build as a config overlay (the ad-hoc `"-"` of `tauri.conf.json` stays for unsigned builds). The `.p8` is
written to `$RUNNER_TEMP` (0600) and exported as `APPLE_API_KEY_PATH`; nothing is echoed. A final step, `always()`, deletes the keychain and the key file. With the certificate
but no API key the app is signed and not notarized (warning); with neither, ad-hoc as before. The signed build uses Tauri's default of the hardened runtime for a real
identity; `Verify the macOS signature` fails the leg if `flags=…runtime` or the microphone entitlement is missing, and for a notarized build runs `stapler validate` and `spctl`.

**Entitlements** (`entitlements.plist`): `audio-input` (microphone) and `network.client` only. No JIT / unsigned-memory entitlement: the page runs in the system's own
WebKit processes (WKWebView), which carry their own entitlements; the app process allocates no executable memory. If Apple's notarization or a first run says otherwise,
add `com.apple.security.cs.allow-jit` there, not before.

The `.dmg` itself is not notarized by Tauri (the `.app` inside is, and stapled), which is enough for Gatekeeper after the app is dragged out; stapling the dmg
(`xcrun notarytool submit` + `stapler staple` on the dmg) is a possible later step. The README's «Open Anyway» steps apply only to unsigned builds.

### 762.3 Updating an ad-hoc build

An ad-hoc build updates itself too (the update is verified by the minisign key, not by Apple), but macOS may forget per-app grants (Accessibility, notifications) when the
signature changes between versions; a Developer ID build keeps them, so signing is worth doing before relying on updates.

### 762.4 Verified and not

Verified 2026-11-29: `cargo test` on the Mac M3 (compiles the new plugins and `updater.rs`, tests for the feed URL and the offer-once rule), `latest_json.py` unit tests,
workflow YAML parses. **Not verified**: the whole workflow (never run, by instruction), `tauri build` with `createUpdaterArtifacts` and the names it produces on each
OS (the copy step assumes `bundle/macos/<name>.app.tar.gz` and `bundle/msi/<name>_*.msi` + `.sig`), the Tauri CLI honouring the `signingIdentity` overlay over the `"-"`
of the base config and adding `--options runtime` (the verify step is there to catch it), notarization and stapling, the plugin reading `pubkey` without `endpoints`
in the config at start, a real update end to end, Windows signing (not done: no certificate).

### 762.5 Manual steps for the owner (nothing of this is in the repository)

1. **Updater key** (done, outside the repo): `/mnt/cache/appdata/eri-desktop-updater/eri-desktop-updater.key` (private, 0600), `.key.pub` (the one in `tauri.conf.json`),
   `key.password` (0600). In GitHub → Settings → Secrets and variables → Actions add `TAURI_SIGNING_PRIVATE_KEY` = the **content** of the `.key` file and
   `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` = the content of `key.password`. Lose the private key and no installed app can ever update (a new key means a manual reinstall): keep a copy.
2. **Apple**: developer.apple.com → Certificates → create «Developer ID Application» (Keychain Access → Certificate Assistant → request a certificate from a CA, then import
   the downloaded `.cer`), export it with its key as `.p12` (a password of your choice), `base64 -i cert.p12 | pbcopy` → secret `APPLE_CERTIFICATE`; `APPLE_CERTIFICATE_PASSWORD`;
   `APPLE_SIGNING_IDENTITY` from `security find-identity -v -p codesigning`. App Store Connect → Users and Access → Integrations → Keys → generate an API key (role Developer):
   issuer id → `APPLE_API_ISSUER`, key id → `APPLE_API_KEY`, the `.p8` text → `APPLE_API_KEY_CONTENT` (it can be downloaded once).
3. The first release with the pipeline: bump `version` in `tauri.conf.json` (CI checks the tag against it), tag `desktop-vX.Y.Z` or dispatch with that tag. Installed apps built **before**
   this change have no updater: one manual install of the first release that has it.
