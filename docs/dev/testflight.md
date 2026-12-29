# TestFlight: archive and upload the iOS apps from the Mac, over SSH

> **This is the fallback path.** The normal way to release is the GitHub workflow `ios-testflight.yml` (hosted macOS runner, approval gate,
> tags `ios-<app>-vX.Y.Z`): see [ios-build-ci.md](ios-build-ci.md), "TestFlight workflow". The script below is the same one the workflow runs,
> so it also serves for a manual run when CI is not available.

**In breve (italiano).** `apps/brain-ios/scripts/testflight.sh <brain|chat|note|task|files|finance> <archive|export|check|validate|upload>` genera il progetto
Xcode (squadra, entitlement, icona, privacy manifest), fa l'archivio Release firmato per l'App Store, lo esporta in `.ipa`, lo controlla e lo
valida, senza GUI e senza toccare il Portachiavi di login (usa un Portachiavi temporaneo con il certificato Apple Distribution). Il numero
di build è automatico (minuti dal 2026-01-01 UTC). `upload` si rifiuta di partire senza `ERI_UPLOAD_OK=1`: lo si imposta solo dopo il via
esplicito del proprietario per quel caricamento. Nel repo non c'è nessun segreto e nessun team id: stanno in `~/.eri-testflight.env` sul Mac (0600).
I passi che solo il proprietario può fare nel portale Apple sono in fondo (sezione 6).

Everything below is English.

## 1. What the script does

| Action | What happens | Needs |
|--------|--------------|-------|
| `archive` | `ruby generate-xcodeproj.rb <App>` with the team, `xcodebuild archive -configuration Release -destination generic/platform=iOS` (this also links the Kotlin/Native framework for `iosArm64` through the "Compile Kotlin" phase), `CURRENT_PROJECT_VERSION=<build>` on the command line so the app and its extensions match | signing material (see 2); `ERI_SIGNING=none` archives unsigned |
| `export` | `xcodebuild -exportArchive`, `method app-store-connect`, `destination export` (never uploads), manual or automatic signing | same |
| `check` | offline report on the archive: Info.plist keys, usage strings, privacy manifest, icons in `Assets.car`, linked frameworks that need a usage string, required-reason API symbols, signed entitlements, embedded profile | none |
| `validate` | `xcrun altool --validate-app` | ASC API key + issuer id + the app record exists in App Store Connect |
| `upload` | `xcrun altool --upload-app` | same + `ERI_UPLOAD_OK=1` (the owner's go, one per upload) |

It takes `~/eri-dev/.heavy.lock` (`mkdir`) before any build and removes it at the end; if the lock exists it waits up to 90 minutes.
Output goes to `~/eri-dev/tf/out/<App>/<build>/` (archive, `.ipa`, logs), nothing inside the repo.

The projects are **generated** for the archive, also ERI Chat: `ERIChat.xcodeproj` is tracked and has no team, entitlements or icon
catalog, the generator output has all three (the rest is identical, compared on 2026-11-30). The script puts the tracked file back
afterwards (`git checkout`) when it runs inside a clone; on an rsync copy there is nothing to restore.

## 2. Signing

`ERI_SIGNING=manual` (default): the archive is built **unsigned** and `export` signs each bundle with `codesign` (extensions first), embedding the App Store profile and using the profile's own `Entitlements` dictionary. Reason, measured on Xcode 26.6: `xcodebuild archive` with a manual App Store profile fails with "Provisioning profile ... doesn't include the Push Notifications capability" (and Time Sensitive) although the profile carries `aps-environment` and the time-sensitive key; the same command passes with an empty entitlements file. The `.ipa` is zipped by the script. An **Apple Distribution** certificate (`.p12`) goes into a temporary keychain created for the run
(search list restored and keychain deleted on exit, the login keychain is neither unlocked nor modified), plus **App Store profiles**,
one per bundle id, **named exactly as the bundle id** in the portal (`PROVISIONING_PROFILE_SPECIFIER=$(PRODUCT_BUNDLE_IDENTIFIER)` covers the app and its
extensions with one setting). For a manual archive the entitlements need `aps-environment = production`: the script sets
`ERI_APS_ENV=production` for the generator; the default `development` stays for device builds signed by Xcode.

`ERI_SIGNING=auto`: Xcode's cloud signing with the API key (`-allowProvisioningUpdates -authenticationKey*`). It registers the identifiers
and creates the profiles and a cloud-managed distribution certificate itself, but it needs a key with the **Admin** (or App Manager) role;
a key with the **Developer** role very probably cannot. Not verified.

`~/.eri-testflight.env` on the Mac (0600, never in the repo):

```
ERI_APPLE_TEAM=<10-character team id>
ERI_SIGNING=manual
ERI_DIST_P12=/Users/<you>/eri-dev/tf/secrets/apple-distribution.p12
ERI_DIST_P12_PASS_FILE=/Users/<you>/eri-dev/tf/secrets/p12.pass
ERI_DIST_TEMP=1                  # the two files above are deleted when the run ends
ERI_PROFILES_DIR=/Users/<you>/eri-dev/tf/secrets/profiles
ERI_ASC_KEY_FILE=/Users/<you>/eri-dev/tf/secrets/AuthKey_<id>.p8
ERI_ASC_KEY_ID=<key id>
ERI_ASC_ISSUER=<issuer id>
```

### Building the .p12 (on the server, where the private key was generated)

The CSR and its key live on the server (the `apple-signing` folder of the server's appdata, `apple-distribution.{csr,key}`, 0600). After Apple returns
`apple-distribution.cer`:

```
cd <appdata>/apple-signing && umask 077
openssl x509 -inform DER -in apple-distribution.cer -out apple-distribution.pem
openssl pkcs12 -export -inkey apple-distribution.key -in apple-distribution.pem -out apple-distribution.p12 \
  -certpbe PBE-SHA1-3DES -keypbe PBE-SHA1-3DES -macalg sha1 -passout file:<passfile>   # legacy algorithms: macOS `security import` rejects the OpenSSL 3 defaults
```

The `.p12`, its password file, the profiles and the `.p8` are copied to the Mac **only into `~/eri-dev/tf/secrets/` (0700) for the run** and
deleted afterwards (`ERI_DIST_TEMP=1` does the first two); say so in the report of every run.

## 3. Build number and version

`CFBundleVersion` = minutes since 2026-01-01 UTC at archive time (about 480 000 in late November 2026): always increasing, the same on the app and its
extensions, no state to keep. Override with `ERI_BUILD_NUMBER`. `CFBundleShortVersionString` is `MARKETING_VERSION`, read from **`apps/brain-ios/VERSION`**
(the one source for the four apps, the same number as the Android release of the moment; the first iOS build went out as `0.1.0` and that must not
happen again); override for one run with `ERI_MARKETING_VERSION`. `testflight.sh` refuses a value that is not `X.Y.Z` and passes it to `xcodebuild`,
so the app and every extension carry it. For a bundle id the version may never go down once a higher one is on App Store Connect, and App Store Connect
wants a build number higher than every earlier upload **of the same version**. Bump the committed default with
`python3 .github/scripts/ios-version-check.py --set X.Y.Z` (VERSION and `ERIChat.xcodeproj` together; CI fails if they differ).
From GitHub the release workflow does it for the run, per app: [`ios-build-ci.md`](ios-build-ci.md), "TestFlight workflow".

## 4. What is in the repo for the store

- Bundle ids: Brain `io.github.enricof64.eri.brain.ios`; Chat `io.github.enricof64.eri.chat.ios` with `.share` and `.widgets`
  (Note `…eri.notes.ios`, Task `…eri.tasks.ios`, same extensions).
- `ITSAppUsesNonExemptEncryption = false` in every app `Info.plist` (HTTPS/TLS and the Keychain only, exempt encryption).
- `apps/brain-ios/Shared/PrivacyInfo.xcprivacy`: no tracking, no collected data, required-reason APIs UserDefaults (CA92.1, 1C8F.1),
  file timestamp (C617.1), system boot time (35F9.1), disk space (E174.1); added as a resource of every app and extension by the generator.
  `check` lists the symbols the binary imports so the categories can be confirmed or trimmed.
- Usage strings in `Info.plist`/the generator: microphone, camera, location when in use, Face ID, local network.
- Icon: the active design option (`design/icons/options/png/B-orb-<app>-dark.png`, 1024 px) flattened without alpha into `Assets.xcassets` by the generator.
- Launch screen: generated (`UILaunchScreen_Generation`), a plain screen.
- Entitlements (generated, ignored by git): push (`aps-environment`, time-sensitive) for the apps; App Group `group.io.github.enricof64.eri`
  only for the apps with a share extension and widgets (Chat, Note, Task; Brain has none).

## 5. Test plans

**(a) Internal testers: no review.** The tester must be a user of the App Store Connect team (up to 100 internal testers), added to an internal TestFlight
group; builds are available a few minutes after processing. A second tester gets an App Store Connect user with a minimal role limited to the one app
(for example *Marketing*, "Access to all apps" off, only ERI Chat), accepts the invitation with her Apple ID, installs the TestFlight app on her iPhone.
Builds expire after 90 days. This is the recommended path.

**(b) External testers: Beta App Review** (first build of each version; guideline 2.1 "App completeness" asks for a working demo account). ERI needs a
server that the reviewer can reach: a private LAN/VPN server is unreachable from Apple. ERI Files and ERI Finance have a built-in demo ("Try the demo" on the first screen); the other apps need the reviewer server of [demo-server.md](demo-server.md) (see [the App Review checklist](../release/app-review/ios-submission-checklist.md)).
What it would take: a public HTTPS endpoint (a cloudflared tunnel, as done for other public APIs) with a sandbox ERI account holding invented data, its
pairing invitation or credentials in the "Review notes" and "Sign-in required" fields, and a short description of the first run. Risk: rejection if the server is
down or the sandbox account is rejected; and a public endpoint to harden. A privacy-policy URL and test contact are also required for external testing.
Do (b) only if someone outside the team must test.

## 6. Manual steps in the Apple portal (the owner)

Current state, where every secret lives and the single remaining step: [`apple-ids-needed.md`](apple-ids-needed.md). Original summary: Issuer id → Apple Distribution certificate from the CSR → App Group →
four App IDs → two app records in App Store Connect → four App Store profiles named as the bundle ids → the second tester as ASC user.
