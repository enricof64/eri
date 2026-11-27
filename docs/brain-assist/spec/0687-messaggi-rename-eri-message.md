## 687. ERI Message: the visible name of the app (2026-11-27, branch `feat/messaggi-design-6`)

Sixth and last step of the design refinement (see §682). The app is shown as **ERI Message**.

### 687.1 What changes and what does not

| Changes (visible) | Stays |
|---|---|
| `app_name` default (Gradle property `brain.messaggi.appName`, env `BRAIN_MESSAGGI_APP_NAME`) | `applicationId` `io.github.enricof64.eri.messaggi` (a new id would lose data, pairing and push) |
| Strings en/it (settings version line, onboarding, SMS rationale), generic notification title, push `appDisplayName` | Release asset names `eri-messaggi-<version>.apk` and the Obtainium regex `^eri-messaggi-` (stable) |
| Catalog name in `.github/android-apps.json`, release workflow comments, READMEs, Gradle comments | Module names (`:app-messaggi`, `:core:messaggi`), Kotlin packages, string keys, the chat list title «Messaggi» |

### 687.2 The catalog reference that pointed nowhere

`.github/android-apps.json` named `android-messaggi-apk.yml` as the workflow of this app; that file never
existed. Today the app is built by `_android-app.yml`, called by `android-apk.yml` on main (every touched app in one
job, same as ERI Brain) and by `android-release.yml` (signed release APKs, `eri-messaggi-<version>.apk`); the
per-app workflows of Chat, Note, Task and Phone are manual only. `_android-app.yml` reads the field as «a
change to this file rebuilds the app», so the entry now says `android-apk.yml`. **No new workflow was created.**

### 687.3 Not done, to decide

- ERI Telefono (`:app-phone`) shows a row labelled «ERI Messaggi» on the contact card. It is another app and
  its screenshots must not change in this series, so it is untouched; renaming it is a one-line change in
  `ContactSections.kt` plus its tests, for a separate PR if wanted.
- Old SPEC sections keep the old name (history).

### 687.4 Tests and what is verified

`MessaggiNotifierTest` updated to the new title; `:app-messaggi` and `:core:messaggi` unit tests, lint,
`SharedStringsInSyncTest`; the JSON catalog still parses. NOT verified: an installed APK's launcher label.
