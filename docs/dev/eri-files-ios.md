# ERI Files on iOS

The iOS app shares its logic and its screens with Android: `:core:files` (contract, HTTP backend, offline stores) and
`:core:filesui` (Compose Multiplatform screens). What iOS adds is small and lives in `iosMain`.

## What is where

| Piece | Module | What it does |
|---|---|---|
| `IosNameNormalizer` | `:core:files` iosMain | NFC through `precomposedStringWithCanonicalMapping`, the twin of the server's `lowercase(NFC(name))`. APFS is case-insensitive and some volumes hand back decomposed (NFD) names, so "Café.txt", "Café.txt" and "CAFÉ.TXT" are one name. Lower-casing stays Kotlin's, never the device locale. Passed to the upload queue and, through `FilesEnv.names`, to the write controller of the screens |
| SQLite | `:core:store` | `openIosSqlDb(path, FilesSchema)`: the same schema and SQL as Android on the system SQLite. Own file `ERIFiles/db/eri-files.db` |
| `IosPdfEngine` | `:core:filesui` iosMain | The `PdfEngine` of S1 on PDFKit: pages as pictures and text search through `findString` (no selection; see [PDF engines](eri-files-pdf-engines.md)). A damaged or locked file opens as null and the screen shows the details card |
| `IosLocalFileHost` | `:core:filesui` iosMain | Chunked, resumable download into `Application Support/ERIFiles/local/<revision>/<real name>` (the real name, so Quick Look shows it and finds the type), the same `LocalFileIndex` as Android, PDF and picture viewers (UIKit decodes HEIC), the system document picker for "Upload files" (each pick is copied under `outgoing/` with an NFC name), Quick Look for "Open with" and the share sheet for "Share" |
| `IosMediaPlayer`, `ZipListing` | `:core:filesui` iosMain, `:core:files` | Audio and video in `AVPlayerViewController`; a ZIP listed from its central directory (no unzip, only the tail of the file is read) |
| `FilesRuntime`, `FilesHooks` | `:app-ios-files` iosMain | The per-profile backend and upload queue held for the whole process (screen and background tasks share ONE queue); the hooks the Swift host calls: register the `BGTaskScheduler` handlers, background and foreground, `eri-files://invitations` links. Spec 1016.4 |
| Keychain | `:core:network` | The token lives in the Keychain through `IosKeychain`, as in the other iOS apps |
| Host app | `:app-ios-files`, `apps/brain-ios/ERIFiles` | Framework `ERIFilesShared`, bundle id `io.github.enricof64.eri.files.ios` (the Android id plus `.ios`, like the other apps) |

Files live in Application Support, not Caches, so a pinned file is not purged by the system, and the folder is excluded from the iCloud backup (it is
a copy of the server).

## Parity with Android (spec 1016)

Since the second round: background uploads (a processing task drains the same queue), a local notification for offered shares and the `eri-files://invitations` link, audio, video and ZIP viewers, and PDF text search (PDFKit `findString`); see spec 1016.4 to 1016.6. None of it could be run here: verify on the Mac and a device (`scripts/ios-verify-all.sh`, then a real upload with the app in the background).

The host also keeps the office PDF preview (`preview/<space>_<item>/<revision>.pdf`), makes thumbnails of PDFs, stages new text files, and shows the document editor in a `WKWebView` (`IosOfficeEditor`, same hardening as Android's). The app wiring mints a short-lived Files session from the ERI token (`FilesSessionProvider`), keeps the share address, the Files server screen, "paste a device token", the profile menu (switch, add, sign out) and wipes the local data of a profile on sign out (`IosFilesStorage`). The gap table is in spec 1016.

## Run it without a server

```
scripts/ios-verify-all.sh                    # ONLY="files" for this app alone: tests, link, build, launch, screenshot
xcrun simctl launch <udid> io.github.enricof64.eri.files.ios -eriDevFixture YES -eriDevOpen "alice/Reports/Quarterly summary.pdf"
```

`-eriDevFixture YES` opens the demo (invented files and a real generated PDF); `-eriDevOpen "space/Folder[/file]"` walks to a folder or opens a file;
`-eriDevServer`, `-eriDevToken` and `-eriDevFilesUrl` use a real server. All of them are ignored in release builds.

## Not done yet

- **Share into ERI Files** (a Share extension): it needs the App Group, so a signed build.
- **Files copied under `outgoing/`** are not swept after their upload yet.
- **A push for ERI Files**: the invitation notification is a local one from a background refresh (spec 1016.4), not an APNs push.
- **Release**: the app is not in the TestFlight catalog (`.github/ios-apps.json`) on purpose: the release planner would pick it as "never released"
  and the run would fail without its Apple profile. Add it together with the profile secrets and a `testflight.sh` entry.
- **Icon**: no `B-orb-files-dark.png` in `design/icons` yet, the project is generated without an app icon.
- **PDF selection, annotation, painting the search match**: PDFKit could do them; they are the level above (see the PDF engine page).
