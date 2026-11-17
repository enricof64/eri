## 295. ERI Chat iOS: attachments in the composer (2026-11-17, branch `feat/ios-chat3-attach-2`)

The «+» of the iOS composer: photo from the library, take a photo, choose a file, like Android's. Linking folders is the
next section. Not done on purpose: an upload progress bar (the files go over the open Assist socket in one burst when the
message is sent, and the chips leave the composer at that moment), a real thumbnail of an image in history (Android shows the
name chip too: there is no thumbnail route).

### 295.1 Contract

- Limits, from the server (SPEC §13.1, `brain-assist/assist/attachments.py`): at most 5 files per message, 50 MB each. The menu
  disables at 5; a file over 50 MB or a sixth file is refused with a plain it/en line and its temporary copy is deleted.
- Sending: for each file `file` (up to 512 KB) or `file_start` + `file_chunk`s + `file_end`, all with the turn id, then the
  `text` message that closes the turn. Same wire messages as Android; the code is now shared: `Attachments.kt`
  (`PendingAttachment`, `AttachmentRules`, base64 from `kotlin.io.encoding`) moved from `app-chat` to `core/chatui` with the same package.
  A message with files and no text is allowed.
- The sent bubble shows the files as name chips above the text (as Android does, also when the chat is reloaded from the server).
- iOS pickers (Kotlin `iosMain`, cinterop, no Swift): photo library = `PHPickerViewController` (out of process: no photo-library
  permission is asked, up to the room left); camera = `UIImagePickerController` after an `AVCaptureDevice` check (asked once, a clear
  message when denied or restricted; the entry is hidden when there is no camera); files = `UIDocumentPickerViewController` with
  `asCopy` (iCloud Drive, On My iPhone, providers). Photos are shrunk to JPEG, 2048 px on the long side, quality 0.85 (HEIC is not
  accepted by the server; Android re-encodes the same way); the chip shows a 96 px preview.
- Picked items are copied to a temporary folder and read at send time; the folder is emptied at launch and each file is deleted when
  removed or sent. The picker is presented from the foreground scene's window (`keyWindow` is nil in a scene app).
- `NSCameraUsageDescription` (Info.plist and the generator row) now says it is used to take a photo and to scan the invitation QR code; no photo-library key is needed (PHPicker runs out of process).
- Debug seams (debug builds only): `-eriDevCanned YES` (pickers return generated pictures and two small files), `-eriDevPick photos|camera|files`.

### 295.2 Tests and what is verified

- `AttachmentRulesTest`: exact base64 (same string as java.util.Base64), the 512 KB split, chunk round-trip, the 5-file and 50 MB rules.
- `ChatAttachmentsTest`: chips add/remove and release copies, the room passed to the picker, notices (too many, too big, camera denied,
  failed), files go before the text, files-only message, bubble shows the files. `:app-chat` unit tests stay green (the file moved).
- Simulator, canned: menu (en), chips (en light, it dark), sent message with photos and file chips, answer streamed.
- NOT verified: the real PHPicker, the real camera and its permission prompt, the document picker on iCloud files, HEIC input, uploads
  near 50 MB over a real network, a real server.
