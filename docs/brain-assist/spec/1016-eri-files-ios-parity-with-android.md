## 1016. ERI Files on iOS: the features Android has and iOS lacked (2026-12-30, branch `ios-files-parity`)

**Problem.** The screens of ERI Files are shared Compose code (`:core:filesui`), so most features reach iOS by themselves. What does not is everything the platform host and the app wiring must provide. A read of `app-files` / `:core:filesui` androidMain against `app-ios-files` / `IosLocalFileHost` at `origin/main` found the gaps below.

**Decision.** Close, in one change, every gap that shared Kotlin plus `iosMain` can close; leave hooks for the two native pieces another change owns (the document scanner and the share extension), and list what still needs a device or Apple signing.

### 1016.1 Gap table

| Feature | Android (where) | iOS before | This change |
|---|---|---|---|
| Browse, sort, spaces, Projects space, folder links, favourites (1012), search, trash, versions, move/copy, To sort filing, downloads area | shared `:core:filesui` | already shared | nothing to do |
| Sign-in with the ERI token without sending it to the Files host | `FilesSessionProvider` + `SessionExchange` in `FilesContainer` | the profile's ERI token was sent to the Files host as it is | session minted at the profile's brain-assist, renewed; a 401 drops it |
| Share links (ERI Share): the public address of the share page | `ShareUrl.clean/derive`, `persistShareBase` | not wired: the address had to be typed every time | derived from the profile or typed once and stored |
| "Files server" screen (address test and save) | `FilesAddressStore` | hidden (no store) | wired, tests the address with the profile's session |
| Paste a device token (self-hosted server, service account), first run and from the server screen | `PasteTokenScreen`, `FilesConnect` | missing | `FilesConnect` plus a first-run screen, texts en + it |
| Profile menu: list of profiles, switch, add a profile, version, sign out | `FilesAccount` with `onSwitch`/`onAddProfile` | sign out only | all of them |
| Sign out wipes what the phone kept | `FilesOwnerData.wipe` + files | cache cleared only | cache, pins, offline copies, previews, queued uploads |
| Office documents: page-for-page PDF preview (1015) | `canStagePreviewPdf` / `stagePreviewPdf` | the app never asked for the PDF | asked; kept as one file per item, drawn with PDFKit |
| Edit in the app (document editor in a web view): Edit, View, New document | `AndroidOfficeEditor` | not offered | `WKWebView` twin with the same hardening (see 1016.2) |
| New text file made in the app | `stageText` | not offered | offered |
| PDF thumbnails in lists; damaged or locked PDF gets the details card | `pdfThumbnail`, `canRender` | icon only; blank viewer | first page through PDFKit; details card |
| Print, scan from a network scanner, scanners and printers | `canPrint`, `DevicesEnv` | done (earlier change) | nothing to do |
| Upload picker, upload queue, Save to Downloads | shared + `AndroidLocalFileHost` | done | nothing to do |
| Demo: invitations, external links, share address | `demoEnv` capabilities | no invitations, no external links, shared-with-me empty | same capabilities and a folder-only space |
| Document scanner (camera, edges, pages to one PDF) | `rememberDocumentScanner` | not offered | **not touched**: another change owns it; `LocalFileHost.rememberDocumentScanner` already returns null, which hides the action |
| Share into ERI Files (system share sheet) | `SendTo` / `AndroidIncomingFiles` | not offered | **not touched**: another change owns the extension and its App Group |
| Audio, video and archive viewers inside the app | `VideoView`, zip listing | details card with "Open with" (Quick Look plays them) | audio and video in the system player, a ZIP listed from its central directory (1016.5); "Open with" stays |
| Background upload worker | `UploadWork` (WorkManager) | the queue runs while the screen is shown | a background processing task drains the same queue (1016.4); not a push, the system decides when |
| Invitation notification and the invitations link | `MainActivity` | none | local notification from a background refresh, URL scheme `eri-files` (1016.4); a real push for ERI Files stays **open** |
| Search inside a PDF | `PdfLogic` search is Android-only | none | PDFKit search with next and previous, page by page (1016.6); selection stays **open** |

### 1016.2 The editor view on iOS

Same contract as Android's: JavaScript on and only in that view; a non-persistent data store (no cookie or storage outlives the screen); no script message handler and no URL scheme handler; top-level navigation only on the editor's origin; a new window, a media-capture request and a motion request refused; a TLS challenge cancelled; an HTTP status of 400 or more for the page itself is a failure; the first load posts the token in the body when the server gave a form. The renewed token and the save request are messages to the page (`OfficeEditing.tokenScript` / `saveScript`). The idle timer is off while the editor is open and restored on close.

### 1016.3 What was verified

Kotlin: the iOS klib compile of `:core:filesui` and `:app-ios-files` (Linux), plus the existing common tests; for 1016.4 to 1016.6 also the JVM tests of `ZipListing`, `InviteNotice`, `FilesLink` and `PdfSearch`. NOT verified for 1016.4 to 1016.6 (no Mac, no device): any Swift (`ERIFilesApp.swift`) and the plist; that the background tasks run and drain a queue; the local notification and its tap; the `eri-files` link; AVKit playback (audio on the silent switch, leaving the screen); PDFKit search results and the search bar on a real PDF; ZIP listing against real archives (also ZIP64 and legacy names). NOT verified on a device or simulator: the editor view (WKWebView behaviour), the PDF staging and drawing, the profile menu, the first-run paste screen, the sign-in session against a real server. Run `scripts/ios-verify-all.sh` on the Mac before a release.

### 1016.4 Background uploads, the invitation notification and the link (2026-12-31, branch `ios-files-gaps`)

**Uploads.** The queue is the common `UploadManager` (open, append in chunks, commit), whose state is in SQLite and survives a kill. A `URLSession` background session does not fit that protocol (the server wants ranged appends under our control), so the iOS twin of Android's `UploadWorker` is a `BGProcessingTask` (`requiresNetworkConnectivity`). When the app leaves the screen with jobs waiting, it submits a request and takes about 25 s of `beginBackgroundTask` so a chunk in flight can end. The task runs the worker's own loop (`UploadManager.drain`, then `UploadWorkPlan.after`: wait here, wake later, finished), and the expiration handler cancels it (the manager puts the job that was cut in the state that asks the server first). A job in a long backoff, or work left when the time runs out, submits the next request. `kickUploads` stays null on purpose: with it set, the Files screen would stop driving the queue, and a background task runs only when the system decides. To make a launch with no screen possible, the per-profile backend and queue moved out of `MainViewController` into `FilesRuntime` (one process-wide holder): the screen and the task share ONE queue per profile, never two drivers. Files copied under `outgoing/` are still not swept after their upload.

**Invitations.** The server's offer notification is a push routed to the person's apps; ERI Files on iOS is not registered for APNs (that needs the push capability, a signed build and a registration route for this app, listed as open). Until then a `BGAppRefreshTask` asks each profile's server for the offers waiting, and for the ones not announced before (`InviteNotice`, ids kept in the user defaults, pruned when an offer is answered) posts one local notification per profile, in generic words (no name on the lock screen), carrying `brain://files/invitations[?id=N]`. It arrives when iOS runs the refresh, not at the moment of the offer. The notification permission is asked once, when a profile exists.

**Link.** The `brain` scheme belongs to ERI Brain on iOS, and two apps registering one scheme leave the system to choose, so ERI Files registers its own: `eri-files://invitations[?id=N]` (`FilesLink`). Both forms are accepted from a notification or from `onOpenURL`; only a numeric id travels. The tap opens the Shared tab on the inbox, as on Android. Known limit, same as Android: a second link while the inbox was already opened and closed does not reopen it. ERI Brain on iOS does not hand a `brain://files/invitations` link to ERI Files yet.

**Info.plist** (no portal change): `BGTaskSchedulerPermittedIdentifiers` (`...files.ios.upload`, `...files.ios.invitations`), `UIBackgroundModes` `processing` and `fetch`, and the `eri-files` URL type.

### 1016.5 Audio, video and archives in the app

Audio and video play from the local copy in `AVPlayerViewController` (AVKit: transport, scrubbing, AirPlay), with the playback audio category; leaving the screen pauses and empties the player. A ZIP is listed by `ZipListing`, a small reader of the central directory that touches only the tail of the file (end record, ZIP64 locator, directory; at most 2000 names; UTF-8 names by the flag, otherwise the bytes as they come), with JVM tests on archives built in the test. A `.gz` or a damaged archive has no listing: `canRender` says no and the details card (with Quick Look) shows. Android keeps its own viewers.

### 1016.6 Search inside a PDF

`PdfDocument` gains `canSearch` and `search(query)` (the page of each match, defaults: none, so Android's renderer and its screen are unchanged). The iOS engine uses PDFKit `findString` (case and accent blind) under the same lock as page drawing, since a PDFKit document is not thread safe. The viewer shows a Search chip only when the engine can; the field runs on the keyboard's search key, then Previous and Next step through the matches (wrapping) and scroll to the page. Not done: the match is not painted on the page, and a scanned page has no text layer (the message says so). Selection stays open.
