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
| Audio, video and archive viewers inside the app | `VideoView`, zip listing | details card with "Open with" (Quick Look plays them) | unchanged: Quick Look is the viewer |
| Background upload worker and upload notification | `UploadWork` (WorkManager) | the queue runs while the screen is shown | **open**: needs BGTaskScheduler and a device |
| Invitation notification and `brain://files/invitations` link | `MainActivity` | none | **open**: needs a URL scheme in the Xcode project and push |
| Search inside a PDF, selection | `PdfLogic` search is Android-only | none | **open** (PDFKit can do it, see the PDF engines page) |

### 1016.2 The editor view on iOS

Same contract as Android's: JavaScript on and only in that view; a non-persistent data store (no cookie or storage outlives the screen); no script message handler and no URL scheme handler; top-level navigation only on the editor's origin; a new window, a media-capture request and a motion request refused; a TLS challenge cancelled; an HTTP status of 400 or more for the page itself is a failure; the first load posts the token in the body when the server gave a form. The renewed token and the save request are messages to the page (`OfficeEditing.tokenScript` / `saveScript`). The idle timer is off while the editor is open and restored on close.

### 1016.3 What was verified

Kotlin: the iOS klib compile of `:core:filesui` and `:app-ios-files` (Linux), plus the existing common tests. NOT verified on a device or simulator: the editor view (WKWebView behaviour), the PDF staging and drawing, the profile menu, the first-run paste screen, the sign-in session against a real server. Run `scripts/ios-verify-all.sh` on the Mac before a release.
