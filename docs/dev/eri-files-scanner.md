[Index](README.md)

# ERI Files document scanner (decision and guide)

**Status:** implemented in `apps/brain-android/core/filesui` (`scan/` packages) and, since the OpenCV engine (spec §1011), in
`apps/brain-android/core/scanengine`. Not yet tried on a real phone (see "Not verified").

Network scanners and printers (eSCL, IPP) are a separate feature: [eri-files-scan-print.md](eri-files-scan-print.md).

## What it does

One scan is one document of 1..N pages that ends up in ONE PDF.

1. **Capture.** A live camera preview with the outline of the sheet drawn over it. A round shutter takes the photo; an **Auto** chip
   takes it by itself once the outline has stayed still for about a second (off by default). Several pages in a row; "From gallery" adds
   existing photos instead.
2. **Edit, per page.** Draggable corner handles on the photo (edges are found automatically and can be corrected, "Find edges" runs
   the detector again, "Whole photo" resets), rotate, move earlier or later, retake, delete, add a page, and a filter: original,
   **Document** (uneven light levelled, paper white), grey, black and white.
3. **Save.** Name (editable, always ends in `.pdf`), file size (Sharp 2480 px / JPEG 90, Normal 2480 / 78, Small 1654 / 65), then the file is
   handed to the same upload path as every other picked file, so the space and folder chosen there apply. A caller that already knows the
   destination can pass `destinationLabel` to `rememberDocumentScanFlow`; it is shown on the last step ("Goes to: ...").

Pages live in the app cache folder (`eri-files/scan2/`: the photos plus one small state file) until the scan is saved or discarded, so a
rotation or the process being killed does not lose them; opening the scanner again resumes at the editor. Camera permission is asked at
run time when the camera opens; if it is refused the screen explains why and offers "Allow", "Open settings" and the gallery (the
`TakePicture` intent is no longer used, so a declared-but-ungranted `CAMERA` cannot crash it).

## Decision: which engine

| Option | Verdict |
|---|---|
| Google Play services document scanner (ML Kit) | **No.** Best UX out of the box, but it needs Google Play services: it does not exist on phones without them (de-Googled ROMs, F-Droid-only users) and a sideloaded Obtainium install would silently lose scanning. The repository deliberately has no Play services dependency. Would have needed an optional flavour plus a fallback anyway, i.e. the work below in addition. |
| OpenCV for Android | **Yes, on Android, since 2026-12-29 (spec §1011)**, in the module `:core:scanengine`, `arm64-v8a` only. The earlier "no" counted 10-20 MB per ABI for a few hundred lines of Kotlin; the measured need is higher (the Canny-based detector is 2000 lines tuned on hundreds of real photos). Size: see "APK size" below. |
| **Pure Kotlin detection and warp + CameraX preview and capture** | First choice, **now the fallback** (`SobelDocumentDetector`: JVM tests, desktop, iOS, phones without the native library). No new licence (CameraX, Apache-2.0, is already shipped by the main app at the same pinned version), nothing leaves the phone, works on every phone with a camera, testable on the JVM with generated images. Cost: we own the algorithm and its limits (below). |
| System camera app only (what shipped before) | Replaced: no edge detection, no live preview, and it crashed when CAMERA was declared but not granted. |

Third-party register: no new component. CameraX (`camera-camera2`, `camera-lifecycle`, `camera-view`) is a Gradle catalog dependency at the
existing `camerax` version; it now also goes into `:core:filesui` (so the ERI Files app). The checksums it pulls in are in
`gradle/verification-metadata.xml`. It follows the repository's no-auto-update policy like the other catalog entries.

**APK size (OpenCV engine):** the ERI Files release APK goes from 6,746,573 bytes (before) to the figure in the PR description (after; measured with
the same release build, R8 on, `arm64-v8a` only). OpenCV 5.0.0.1 is Apache-2.0; its checksums are in `gradle/verification-metadata.xml`.
Emulators on x86_64 get no native library and use the fallback detector.

**APK size (CameraX, earlier step):** about 0 for the main app (CameraX is already there); the ERI Files app gains the CameraX libraries, roughly 1 to 2 MB before
R8 (estimate, not measured on a release build), plus about 40 KB of our code.

## Against what scanners usually offer

Checked against the feature set that document scanners commonly have (no product is named; the list is what people expect):

| Feature | State |
|---|---|
| Live preview with the outline of the sheet | done |
| Auto-capture when the sheet is steady | done (optional, off by default) |
| Manual shutter, several pages in a row | done |
| Automatic edge detection and perspective correction | done (limits below) |
| Manual corner adjustment | done |
| Rotate, reorder, delete, retake, add a page | done |
| Filters: original, enhanced document, grey, black and white | done |
| One multi-page PDF, editable name, size presets | done |
| Import existing photos | done (gallery, several at once) |
| Export as separate images | not done (PDF only) |
| Flash / torch, tap to focus | done (torch chip when the phone has a flash unit; tap on the preview meters focus and exposure) |
| Text layer (OCR) in the PDF | not done here; the server pipeline reads the uploaded file |
| Shadow removal, white balance, deskew, automatic filter | done (the engine's "Document" look, "Auto", tilt above 0.5 degrees straightened) |
| Curl and glare removal | not done |
| Magnifier while dragging a corner | not done |

## The OpenCV engine (`:core:scanengine`)

Android only, Apache-2.0 per file (derived from the OpenScan fork; see `core/scanengine/NOTICE.md`). The screens talk to the interface
`DocumentDetector` (commonMain); `OpenCvDocumentDetector` implements it over the engine and `FallbackDocumentDetector` drops to
`SobelDocumentDetector` when the native library throws.

| Piece | Where it is used |
|---|---|
| `ScanPipeline.detectQuad` (Canny pyramid, paper mask, texture rescue, edge-support scoring) | live outline (RGBA frames, one per 160 ms), editor "Find edges" |
| `CaptureRefine` (fresh pass, half-scale retry, sub-pixel polish) + `QuadPlausibility` | after every shot and every gallery import, on a copy of at most 3200 px; the result sets the page flag "check the corners" |
| `Sharpness` (Laplacian variance, threshold 120) | camera: up to 3 shots, sharpest kept (`BlurGate`) |
| `LensPicker` | camera: the back lens with the biggest still |
| AF/AE metering before the shutter, tap to focus, torch | camera |
| `ScanPipeline.deskew`, `FilterPixels` (white balance and shadows per channel, unsharp, `pickAuto`) | page rendering: every filter but "Original" is deskewed; "Document" and "Auto" use `FilterPixels` |
| `QuadIou`, `EvalScore`, `RealDpi` | evaluation helpers (not used by the screens) |

Not ported on purpose: the fork's learned second-opinion detector (the "hybrid default" is being finished in the fork and will follow as
its own change), its network upload, update check, database and PDF writer. OCR stays on the server (ocr-proxy to PaddleOCR).
Not ported yet: the magnifier while dragging a corner.

iOS: the system document scanner (VisionKit) is the only scanner there, no OpenCV; see "iOS" below.

## How it works (the pure-Kotlin detector, the fallback)

All of it is plain Kotlin in `commonMain` (it also compiles for iOS; the screens are Android only for now).

- `DocumentDetector`: shrink to 320 px, blur, Sobel gradient, thin the ridges, keep the strong ones (threshold follows the picture's
  own noise), group into connected edge sets, convex hull, largest quadrilateral inside the hull, and score by how much of its
  outline is really backed by edges. No quad is returned when nothing convincing is found; the editor then starts from the whole photo.
- `PerspectiveWarp`: homography of the four corners to a rectangle, bilinear sampling, long side capped at 2480 px.
- `ScanFilters`: paper level estimated by block maxima (ink is thinner than a block), divided out; Otsu threshold for black and white.
- `ScanPdf`: a dependency-free PDF writer, one JPEG per page (`DCTDecode`) on an A4-width page of the picture's aspect. Quality and
  size are the three presets above. **Deviation from "reuse the existing writer":** the old one draws bitmaps through Android's `PdfDocument`,
  which has no JPEG quality setting and stores pages losslessly (large files); a real two-page file written by this code opens in two
  independent parsers (checked with PyMuPDF and pypdf on the file the test leaves in `build/reports/sample-scan.pdf`).
- `ScanSession`: the page list and its edits (move, delete, replace), serialised to the cache folder.
- Memory: detection runs on a 320 px copy, live frames on the camera's 640x480 Y plane, the editor on copies of at most about 1100 px,
  and export decodes one page at a time (long side kept between 2480 and 4960 px by the decoder's power-of-two sampling), then
  straightens it to at most 2480 px. All of it runs off the main thread. **Known limit:** on a 50 MP photo the export briefly holds the
  decoded bitmap and its pixel array (about 100 MB); the app is not asked for a large heap.
- Saving the state file never deletes photos (a photo can be on disk before it is a page); leftovers are swept only when the scanner is opened.

## Quality check (generated scenes only)

`DocumentDetectorQualityTest` generates a sheet (turned, perspective-skewed, with text-like bars) on a noisy, unevenly lit background and
compares the found corners with the truth; the report is written to `core/filesui/build/reports/scan-quality.txt`. 40 scenes per row,
"found within 2.5%" means the mean corner error is under 2.5% of the picture diagonal:

```
scene set                            n  found  within2.5%  meanErr%  maxErr%
c=110 noise=6.0 turn=25 skew=0.05     40     39         39      0.26     0.41
c=90 noise=10.0 turn=25 skew=0.05     40     40         40      0.27     0.47
c=60 noise=10.0 turn=25 skew=0.05     40     40         40      0.27     0.43
c=40 noise=8.0 turn=25 skew=0.05      40     40         40      0.26     0.48
c=90 noise=18.0 turn=25 skew=0.05     40     40         40      0.27     0.46
c=90 noise=10.0 turn=45 skew=0.05     40     40         38      2.11    38.19
c=90 noise=10.0 turn=25 skew=0.12     40     39         39      0.32     0.70
c=25 noise=25.0 turn=40 skew=0.1      40      0          0      0.00     0.00
```

(`c` is the paper-over-table brightness difference in levels, `turn` the largest rotation in degrees, `skew` how far the corners are pushed.)
Read it honestly: these scenes are clean polygons with sharp edges. Rows 1-5 and 7 are the realistic cases and pass; a sheet turned near
45 degrees can produce a wrong quad (the corner picker prefers the largest area), and a sheet almost as bright as the table under heavy
noise (last row) is not found, so the editor falls back to the whole photo and the person drags the corners. **No real document and no real
camera was used**; behaviour on shadows, a cluttered desk, a curled page, glare or a table with a strong pattern is unknown until tried.

## Evaluation

- CI and `./gradlew :core:filesui:testDebugUnitTest :core:scanengine:testDebugUnitTest`: generated scenes for the pure detector, and the
  pure parts of the engine (plausibility, pick of candidates, deskew angle, white balance, sharpness, lens pick, IoU) on the JVM.
  **OpenCV itself cannot run on the JVM** (the AAR carries Android libraries only): the OpenCV detector is never exercised by CI.
- No real document photo is ever committed.

### Private corpus runner

`scripts/scan-eval/run-gold.sh` (design; the instrumentation class `GoldCorpusEval` it calls is not written yet): the corpus lives
outside git (`ERI_SCAN_CORPUS`, refused if inside the repository) as `photos/<case>.jpg` plus `manifest.json` with hand-verified corners;
`--check` validates it on the host, a full run pushes it to a phone, runs detection plus refinement per photo with the engine, scores the
IoU against the truth and prints aggregates only (detection rate, median and p90 IoU, share at or above 0.9, flagged rate, ms per photo).
Gates: detection at least 0.95, median IoU at least 0.9, no photo worse than 0.05 against the previous run.

## iOS

The ERI Files iOS app has no scanner screen today. The plan is the system document scanner (`VNDocumentCameraViewController`), whose pages
(already cropped and corrected by the system) become `ScanPage` images with the full-frame quad and go through the same `ScanPdf` and upload path.
This needs a Mac to build and try; none was reachable when this change was made, so see "Not done / not verified".

## Not done / not verified

- Not tried on a device (no phone was available to the agent): the CameraX binding, the preview/overlay alignment, the auto-shutter timing,
  the permission flow on a real OS and the drag handles' feel are written to the documentation of the libraries, compiled and linted,
  not exercised.
- The OpenCV engine, the camera changes (RGBA analysis, lens choice, AF/AE hold, tap to focus, torch, blur retakes) and the new filters were
  compiled and unit-tested only where they are pure; nothing ran on a phone. The numbers of the fork (IoU, latency) were measured by its own
  harness on its own corpus and are not repeated here.
- iOS: no VisionKit entry point was written. It would be Kotlin in `iosMain` over `platform.VisionKit` or Swift in `ERIFiles`; neither can be linked, run or tried without a Mac (unreachable), and a blind Swift/cinterop file risks breaking the iOS build checks, so it is specified here and in §1011.5 only.
- No OCR or text layer in the PDF (the server pipeline reads the file after upload).
- No magnifier while dragging a corner, no curl or glare correction, iOS has no scanner screen yet.
- French strings: the module only has English and Italian so far; both are provided.
