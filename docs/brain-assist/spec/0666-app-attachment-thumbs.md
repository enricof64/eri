## 666. App attachment thumbnails and image viewer (2026-11-26, branch `feat/app-attachment-thumbs`)

Phase 2 of §665 (contract §313.1/§313.2), shared KMP code for Android and iOS. A sent image with a stored copy,
a `thumb` and a known size is drawn in the bubble as a picture instead of the chip; tap opens a full-screen viewer.

### 666.1 Behaviour

- Thumbnail: fixed aspect ratio from `width`/`height` (kept between 1:2 and 2.2:1, max 220x260 dp), loaded when it
  comes on screen with `GET /v1/history/attachments/{id}?variant=thumb`. Role Button, description «Immagine: nome».
  Any other attachment (no `thumb`, no copy, not an image, size unknown, offline copy) stays the §665 chip; a thumbnail
  that cannot be loaded falls back to that chip.
- Viewer: dialog on black, swipe between the message's pictures (`HorizontalPager`), pinch to zoom (1x-5x), drag to
  pan, double tap to reset, counter «n/m», close button. It loads `variant=original` and shows the thumbnail meanwhile;
  if both fail it says «non più disponibile». One finger at 1x belongs to the pager, never to the image.
- Loading: no new library (Coil is not in the app). Bytes come from `HistoryApi.attachmentBytes` with the session's
  Bearer token (no signed link involved, so no URL to leak), decoded with Compose Multiplatform's `decodeToImageBitmap`.
  Decoded thumbnails live in a per-chat in-memory LRU of 48; originals are not kept; nothing is written to disk.
  No WebView; nothing is logged.
- Deliberate visible change on Android: only chats that contain sent images with a stored copy. Chats without them
  are unchanged.

### 666.2 Tests and what is verified

Verified: unit tests (which attachments are pictures, ratio band, failed fetch or undecodable bytes give the chip
fallback, `attachmentBytes` is a GET with Bearer and `variant`), Android unit tests, iOS klib compile of
`core:network` and `core:chatui`, `i18n-check`/`i18n-lint`, Android screenshot parity before/after: 360 shots byte-identical (the fixtures have no stored images).
NOT verified: real pinch/pan/swipe feel on a phone or simulator (the gesture code is untested by machine), the picture
rendering of real WebP/JPEG/PNG on both platforms, memory use with many images, EXIF orientation of originals
(the server applies it for thumbs), the system share/save of an image (not offered here, still open from §313.2).
