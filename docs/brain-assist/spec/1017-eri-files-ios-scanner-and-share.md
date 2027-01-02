## 1017. ERI Files on iOS: document scanner and "Share to ERI Files" (2026-12-30, branch `ios-files-scanner`)

Brings to the iOS app the two things Android has: scanning paper into one PDF, and receiving files from other apps. Follows §1011.5
(the system scanner is the only iOS scanner) and spec 470 (share extensions write to an App Group inbox).

### 1017.1 Scanner

- Entry: the existing "Scan document" action (`LocalFileHost.rememberDocumentScanner`), so the choice of space and folder, the quota and the
  upload queue are the callers' and identical to Android. The host returns `null` where `VNDocumentCameraViewController.isSupported` is false.
- Capture and page edit (crop, rotate, filter, retake, delete) are the system's. After "Save" the app asks for a name and a size
  (`ScanNameDialog`, same words and presets as Android: Sharp / Normal / Small).
- Output: one PDF, built with the shared `ScanPdf` writer from one JPEG per page, each page scaled to the preset's long side
  (`ScanSizing.fit`, never enlarged) and drawn into an opaque RGB bitmap first so the JPEG is always baseline RGB. Pages are encoded one at a time.
- Name: `ScanNames.fileName(typed, "<Scan> yyyy-MM-dd HH-mm")`, always ending in `.pdf`; the default comes from `ScanNames.defaultName`,
  now used by Android too.
- Camera permission text (en and it) names document scanning as well as the QR invitation.
- `ScanPdf` rather than PDFKit: one writer for both platforms, same files and presets, and it is unit-tested in commonTest.

### 1017.2 Share to ERI Files

- Extension `ERIFilesShare` (same `ShareViewController.swift` as chat, note and task; behaviour driven by optional Info.plist keys whose
  defaults are the old values): accepts files, pictures, movies and one web link; keeps pictures as they are; at most 20 items of 500 MB.
  It does no networking: it copies into `Inbox/files/<id>/` of the App Group `group.io.github.enricof64.eri` and writes `manifest.json` last.
- The app drains the inbox when it comes to the front (`IosSharedFiles`), copies the files to `Application Support/ERIFiles/shared-in/<id>/`
  (a queued upload may run long after) and shows `ShareToFilesScreen` (the Android share screen) over the files; nothing is sent until the
  person picks a folder. With no signed-in profile the screen is not reached and the share stays in the inbox (forgotten after 3 days, spec 470).
- Pure rules, shared and tested (`SharedToFiles`): a file name from the manifest must be one plain path component (no separator, no hidden
  name); shown names are cleaned; a web link becomes `<title or host>.url` containing an internet shortcut; at most 50 items per share.
- Without the App Group (builds with no team) there is no extension and nothing arrives.

### 1017.3 Owner steps

Register `group.io.github.enricof64.eri` on `io.github.enricof64.eri.files.ios` and on the new App ID `io.github.enricof64.eri.files.ios.share`;
then regenerate their profiles. The `files)` line of `apps/brain-ios/scripts/testflight.sh` no longer sets `ERI_APP_GROUP=0`.

### 1017.4 Not verified

The VisionKit camera, the Share extension's Swift, the App Group and every on-device behaviour (no Mac was reachable; the camera cannot be
exercised on the server). The Kotlin compiles for iOS on Linux and the pure logic has unit tests.
