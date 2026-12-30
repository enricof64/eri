## 1011. ERI Files scanner: OpenCV engine on Android, system scanner on iOS (2026-12-29, branch `feat/scan-engine-opencv`)

Replaces the "no OpenCV" decision of `docs/dev/eri-files-scanner.md` (the pure-Kotlin detector stays, as the fallback). Decided by the owner:
OpenCV inside ERI Files on Android only; OCR stays on the server; iOS uses the system document scanner only.

### 1011.1 Contract

- `DocumentDetector { name; detect(frame: PixelImage): Quad? }` in `:core:filesui` commonMain. `Quad` is four corners as fractions of the frame.
  Implementations: `SobelDocumentDetector` (plain Kotlin, JVM tests, desktop, iOS, no native library) and `OpenCvDocumentDetector`
  (androidMain, over `:core:scanengine`). `FallbackDocumentDetector(primary, fallback)` answers with the fallback only when the primary
  throws; "nothing found" is an answer.
- `:core:scanengine` is an Android-only module and knows nothing about the screens: Bitmap in, pixel-space corners (`FloatArray(8)`) out.
  Parts: sheet detection (Canny pyramid, paper mask, edge-support scoring), post-capture refinement (`CaptureRefine`: fresh pass, half-scale
  retry, sub-pixel polish), plausibility gate (`QuadPlausibility`), deskew, per-channel white balance and shadow removal
  (`FilterPixels`), sharpness measure, lens picker, quad IoU and score helpers for evaluation.
- Files derived from the OpenScan fork are Apache-2.0 per file (header, `core/scanengine/NOTICE.md`, `LICENSES/Apache-2.0.txt`,
  THIRD_PARTY_NOTICES). The fork's upload/update/network code, database, PDF writer and learned detector are NOT ported.

### 1011.2 Behaviour

- Live: RGBA frames (4:3, about 1280 px), at most one analysis per 160 ms, outline from the engine.
- Shot: the lens with the biggest still, focus and exposure metered on the centre (or on a tap) and held about 0.45 s before the shutter,
  optional torch, sharpness gate (Laplacian variance under 120 means a retake, up to 3 attempts, the sharpest kept, a notice if none passed).
- After the shot: refinement on a bounded copy (long side 1600..3200 px), never the full still; a flagged result sets the page's
  `needsCheck` and the editor shows "check the corners" until a corner is moved.
- Pages: the filter "Auto" (dense ink gives black and white, otherwise Document) joins the four existing ones; every filter but "Original"
  first straightens a text tilt above 0.5 degrees (the uncovered corners are white). "Document" uses the engine's white balance and shadow removal.
- Session file: a fifth field `check` is written only for flagged pages; four-field lines still load.
- Native library unavailable (x86_64 emulator, damaged install): the pure detector answers and pages it cannot place are flagged.

### 1011.3 Packaging

`app-files` keeps `arm64-v8a` only. OpenCV 5.0.0.1 (16 kB page-size ready). No new permission and no network use.

### 1011.4 Evaluation

CI: generated scenes only (no real photo in the repository). Private corpus: a runner outside git (`docs/dev/eri-files-scanner.md`, "Private corpus runner").

### 1011.5 iOS

The system document scanner (VisionKit) is the only iOS scanner; no OpenCV on iOS. See `docs/dev/eri-files-scanner.md` for what is in place.

See spec 1017 for what was built on iOS (system scanner into one PDF, and the Share extension).
