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
| Magnifier while dragging a corner, fine corner nudging (1 or 10 photo pixels) | done (see "Corner editor: loupe and fine adjust") |
| Spoken and written guidance while framing ("Hold steady", "More light", "Show all four corners") | done (see "Capture guidance") |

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

iOS: the system document scanner (VisionKit) is the only scanner there, no OpenCV; see "iOS" below.

## How it works (the pure-Kotlin detector, the fallback)

All of it is plain Kotlin in `commonMain` (it also compiles for iOS; the screens are Android only for now).

- `DocumentDetector`: shrink to 320 px, blur, Sobel gradient, thin the ridges, keep the strong ones (threshold follows the picture's
  own noise), group into connected edge sets, convex hull, largest quadrilateral inside the hull, and score by how much of its
  outline is really backed by edges. No quad is returned when nothing convincing is found; the editor then starts from the whole photo. Two additions of 2026-12-30, both only
  reached when the plain reading fails: a **second, more sensitive pass** (edge threshold floor 24 instead of 48 grey levels, three times the
  gap closing, hull over the real edge pixels) runs only when the first pass found nothing, and the **extended sides** reading (the four
  longest hull sides, near-collinear edges merged, each as a line; the corners are where neighbouring lines cross) replaces the
  four-hull-vertices quad only when that one fails the shape or support test, which is what a thumb over one corner does. The label of
  the first corner of a sheet turned about 45 degrees is arbitrary (it has no top); the editor's rotate button fixes the orientation.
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
"found within 2.5%" means the mean corner error is under 2.5% of the picture diagonal, and the error ignores which corner is called first
(a sheet near 45 degrees has no top). Measured 2026-12-30 on the pure-Kotlin detector:

```
scene set                            n  found  within2.5%  meanErr%  maxErr%
c=110 noise=6.0 turn=25 skew=0.05     40     40         40      0.26     0.41
c=90 noise=10.0 turn=25 skew=0.05     40     40         40      0.27     0.47
c=60 noise=10.0 turn=25 skew=0.05     40     40         40      0.27     0.43
c=40 noise=8.0 turn=25 skew=0.05      40     40         40      0.26     0.48
c=90 noise=18.0 turn=25 skew=0.05     40     40         40      0.27     0.46
c=90 noise=10.0 turn=45 skew=0.05     40     40         40      0.28     0.50
c=90 noise=10.0 turn=25 skew=0.12     40     39         39      0.32     0.70
c=25 noise=25.0 turn=40 skew=0.1      40     34         34      0.56     1.09
```

(`c` is the paper-over-table brightness difference in levels, `turn` the largest rotation in degrees, `skew` how far the corners are pushed.)
Before the changes of 2026-12-30 the 45-degree row read 38 of 40 within 2.5% with a worst error of 38%, and the last row found nothing (0 of 40).
The 45-degree failures were not the detector: the generated sheet was cut by the frame at 45 degrees (truth outside the picture) and the
scoring compared corner labels (a diamond has no top-left). The last row is the sensitive second pass.

`HardScenesTest` (30 scenes per line, noise 4-8, all generated) covers the three cases the first version could not:

| Case | Result (within 2.5% of the diagonal unless noted) |
|---|---|
| Light paper on a light table, 60 / 45 levels brighter | 30 / 30 and 30 / 30 (mean error 0.26%) |
| the same, 35 / 25 levels brighter | 24 / 30 and 27 / 30, always a quad (mean error 2.3% / 1.5%): at the limit of what edges show |
| Sheet turned 45, -45, 40, 35 degrees (kept inside the frame) | 30 / 30 for each (mean error 0.5% at 45 degrees) |
| A thumb (table-coloured disc of 8%, 14%, 20% of the short side) over one corner | 30 / 30 within 8% for each, mean error 0.5-0.7%; before: 3, 2 and 4 of 30 found at all |

Read it honestly: these scenes are clean polygons with sharp edges. **No real document and no real camera was used**; behaviour on shadows,
a cluttered desk, a curled page, glare, a patterned table or a hand with fingers along an edge is unknown until tried (the private corpus
below is for that).

## Corner editor: loupe and fine adjust

`CropPane` in `ScanEditorScreen.kt`; the maths is pure and tested (`CornerAdjust`, `CornerAdjustTest`).

- **Loupe.** While a corner is dragged (and while the fine-adjust panel is open for the selected corner) a round window, 120 dp, shows the
  photo three times larger around that corner with a crosshair on it. It draws a sub-rectangle of the picture the editor already holds (no
  copy of the bitmap), slides inside the picture near an edge so it never shows blank space, and sits at the top of the editor, or at the
  bottom when the corner is in the upper 38% so it never covers the corner being moved.
- **Fine adjust.** A "Fine adjust" button under the photo opens a panel: four corner buttons named by position ("Top left corner" ...; a chip announces "selected" itself), a step switch (1 or 10 pixels of the full-size photo, not of the screen) and four arrow buttons with spoken
  labels ("Move the corner left"...). A drag also selects its corner. A move that would make the outline concave, or leave the photo, is
  not applied. Every press is saved like the end of a drag.
- **Screen reader.** Dragging cannot be done from TalkBack; the panel is the equivalent, with the same result. The photo area announces how
  to use it, and the loupe is labelled as a magnified view.

## Capture guidance

`ScanGuidance` (pure; `CornerAdjustTest.kt` has its tests) picks one line for the camera screen from the analysed frame, in this order:
"More light" (mean brightness of the preview below 55 of 255, until it climbs above 70: no flicker), the find prompt (no sheet),
"Show all four corners" (a corner of the found sheet touches the frame edge, within 0.6%), "Hold steady" (the outline moved more than 2%
since the previous frame), "Sheet found. Hold still." with the auto-shutter on, else "Sheet found." A new line is shown only after it has
been the answer for three analysed frames in a row (`HintDebouncer`), so hand shake does not make it flip. The line is a live region, so a
screen reader says it whenever it changes; the shutter is exposed as a button. English and Italian; the thresholds were chosen on generated
numbers, not tuned on real previews.

## Should "Auto" be the default filter? (generated pages, 2026-12-30)

Decision: **no, "Document" stays the default.** Generated pages only, no real photo: 6 pages of each of 6 kinds (text, table, page with a
picture, cast shadow, faded print, dense form), 600 x 800, lit unevenly with a colour cast and noise, true ink and paper masks known
(`AutoFilterEvalTest` in `:core:filesui`, scoring `ScanLook.apply`, the very code the page renderer calls; report in `core/filesui/build/reports/scan-auto-eval.txt`). Composite = mean of paper whiteness, paper
evenness, ink contrast, text legibility (F1 of the ink recovered by a threshold against the true ink) and, for the picture pages, the
correlation with the clean picture.

```
kind     original  document  b/w     auto    auto chose b/w
text       0.792     0.903   1.000   0.903   0/6
table      0.790     0.925   1.000   0.975   4/6
picture    0.803     0.865   0.958   0.958   6/6   (picture correlation: document 0.931, auto 0.789)
shadow     0.573     0.880   1.000   1.000   6/6
faded      0.535     0.722   0.997   0.997   6/6
dense      0.726     0.989   1.000   1.000   6/6
ALL        0.703     0.881   0.993   0.972
```

Rule (the composite and the first two conditions were fixed before looking; the picture gate was added after the first run showed that the composite cannot see a lost picture): Auto becomes the default only if it beats Document overall by 0.02, loses by less than 0.05 on every kind, and keeps
the picture within 0.05. Result: overall +0.091, worst kind +0.000, **picture -0.142: it fails the picture gate and only that one.** On
text pages it is as good as Document or better on every kind (shadows, tables, dense forms and faded print gain most; the black and white
of the app is Otsu-thresholded, so a faded page survives it). The reason for the failure is in the last column: `pickAuto` chose black
and white for all six picture pages, and a page with a picture then loses the picture. Document stays the default because its failure
mode is mild (a slightly grey paper) where Auto's is a destroyed picture. Note the composite flatters black and white (0.993 overall, a
filter that always binarised would "win"): it does not see a lost picture, which is why the picture has a gate of its own. The way to
make Auto the default is a `pickAuto` that keeps colour when the page has picture-like mid-tones (a separate change, to be re-scored
against this table). Real photos may differ: **this needs the owner's photos**.

## Evaluation

- CI and `./gradlew :core:filesui:testDebugUnitTest :core:scanengine:testDebugUnitTest`: generated scenes for the pure detector, and the
  pure parts of the engine (plausibility, pick of candidates, deskew angle, white balance, sharpness, lens pick, IoU) on the JVM.
  **OpenCV itself cannot run on the JVM** (the AAR carries Android libraries only): the OpenCV detector is never exercised by CI.
- No real document photo is ever committed.

### Private corpus runner

`scripts/scan-eval/run-gold.sh` plus the instrumentation `GoldCorpusEval` (`core/scanengine/src/androidTest`; a plain `android.app.Instrumentation`, so the test APK needs no test library and the dependency checksums stay as they are). The corpus lives
outside git (`ERI_SCAN_CORPUS`; the script refuses a folder inside any git working tree, symlinks resolved, and so does the class) as
`photos/<case>.jpg` plus `manifest.json`:

```json
{"images": [{"file": "case01.jpg", "truth": [x0,y0, x1,y1, x2,y2, x3,y3]}, {"file": "case02.jpg"}]}
```

`truth` = the four corners, top-left, top-right, bottom-right, bottom-left, in pixels of the **upright** photo (EXIF orientation applied),
full size. It is optional: a photo without it counts for detection, flag rate and latency, not for IoU.

- `ERI_SCAN_CORPUS=<folder> scripts/scan-eval/run-gold.sh --check` runs on the host, needs no phone, prints counts only: photos listed
  and present, readable as JPEG or PNG, no duplicates, every truth inside the photo and a clockwise convex quadrilateral of 5% to 105% of
  its area.
- A full run (`--device <serial>` optional; arm64 phone, USB debugging) pushes the folder to `/data/local/tmp/eri-scan-gold`, runs `ScanPipeline.detectQuad` and then
  `CaptureRefine.refine` (what the scanner does on a shot) on a copy with the long side at most 3200 px, scores the final quad against the
  truth with `QuadIou`, and prints **one line of aggregates**: `cases withTruth detection medianIoU p90IoU atLeast0.9 flagged meanMs p95Ms`.
  Detection, flag rate and time are over every photo, the IoU figures over the photos with truth (-1 when there are none, so a first
  batch without truth still gives the first three). A photo with truth and no quad is a miss and counts as IoU 0, so the median cannot hide it; "p90" is the IoU that 90% of the cases reach
  (the lower tail). Per-case numbers (file name, IoU, ms, flag) go to `results.json` in the private output folder only, and the photos
  are deleted from the phone at the end, also when the run fails (an exit trap). Not verified on a phone: whether the test APK may write `results.json` into `/data/local/tmp` on a recent Android (SELinux); the script `chmod`s the folder, and if it is refused point `-e corpus` at the app's own folder and pull from there. `GoldStats` holds the pure part (percentiles, the repository guard) and is unit-tested.
- Build and install the two APKs once: `./gradlew :core:scanengine:assembleDebugAndroidTest` (the library has no app of its own, so the
  test APK carries the engine; `adb install -r` it, then run the script). arm64 phone only: the OpenCV library has no other ABI here.
- Gates from the plan: detection at least 0.95, median IoU at least 0.9, no photo worse than 0.05 against the previous run.

**Getting the photos from the ERI Files folder "Scanner prova" into the private corpus.** Take the phone photos in the normal camera app
(not through the scanner, so the corpus holds what the detector must cope with) and drop them in the ERI Files folder "Scanner prova". Then,
on a machine that is NOT a clone of the repository (the check refuses otherwise), in a private folder of your choice:

```
mkdir -p "$ERI_SCAN_CORPUS/photos"
# any one of:
#  a) ERI Files app: open the folder, select the photos and save/share them to a folder of the machine (one by one is fine for 30)
#  b) WebDAV, token as the password (docs/dev/eri-files-webdav-clients.md):
#       rclone copy ":webdav,url=https://<your-host>/dav/<space>/,user=any,pass=$(rclone obscure <token>):Scanner prova" "$ERI_SCAN_CORPUS/photos"
#  c) the Mac sync folder: copy "Scanner prova" into photos/
```

Keep the original JPEGs (EXIF orientation matters; do not re-save them). Then create `manifest.json` with one `{"file": "<name>"}` per photo
and add `truth` for each: open the photo in any image viewer or editor that shows the pixel under the cursor, and write the four corners clockwise from the top-left, in full-size pixels of the upright photo. 20 to 30 photos with truth
are enough for the gates above; a first run without truth already reports detection, flag rate and latency. Run `--check`, then the run.
Never copy the folder, a result file or a screenshot of a photo into the repository, a PR or a chat.

## iOS

The ERI Files iOS app scans with the system document camera (`VNDocumentCameraViewController`, spec 1017): the system finds and straightens
the sheet and offers retake, crop, rotate and filters for every page, so there is no editor of our own. The pages are scaled to the
size preset's long side, encoded as JPEG and written as ONE PDF with the same `ScanPdf` writer, `ScanQuality` presets and `ScanNames` rule
as Android (the default name "Scan yyyy-MM-dd HH-mm" is `ScanNames.defaultName`, shared). The PDF is staged like a picked file and goes
through the unchanged "Scan document" entry of the add menu, which asks for the space and folder and queues the upload. No scanner action is
shown where the device has no document camera (the simulator). Code: `IosDocumentScan.kt` (iosMain), `ScanNameDialog.kt` (commonMain).

Share to ERI Files: a Share extension (`ERIFilesShare`, `apps/brain-ios/ShareExtension/Info-files.plist`) takes files, pictures, movies and
one web link, and copies them to the App Group inbox (`Inbox/files/<id>/`, spec 470). When the app comes to the front it moves them to
`Application Support/ERIFiles/shared-in/` and shows the same "Send to ERI Files" screen as the Android share sheet. A shared link is saved as an
internet shortcut (`<title or host>.url`). Pure rules (safe names, link detection, bounds): `SharedToFiles` in `IncomingShares.kt`, tested.

## Not done / not verified

- Not tried on a device (no phone was available to the agent): the CameraX binding, the preview/overlay alignment, the auto-shutter timing,
  the permission flow on a real OS and the drag handles' feel are written to the documentation of the libraries, compiled and linted,
  not exercised.
- The OpenCV engine, the camera changes (RGBA analysis, lens choice, AF/AE hold, tap to focus, torch, blur retakes) and the new filters were
  compiled and unit-tested only where they are pure; nothing ran on a phone. The numbers of the fork (IoU, latency) were measured by its own
  harness on its own corpus and are not repeated here.
- iOS (spec 1017): the Kotlin is compiled for iOS on Linux (klib) and its pure parts are unit-tested; NOT verified without a Mac: the
  VisionKit camera at runtime (permission prompt, page quality, memory with many pages), the link step, the Share extension's Swift (never compiled
  here), the App Group, and the extension's behaviour on a device. The Ruby project-generator test was updated but not run (no Ruby on the server).
- Owner step for the Share extension: register the App Group `group.io.github.enricof64.eri` on the App IDs `io.github.enricof64.eri.files.ios`
  and `io.github.enricof64.eri.files.ios.share` and regenerate their profiles. The `ERI_APP_GROUP=0` workaround has been removed from the `files)`
  line of `apps/brain-ios/scripts/testflight.sh` (Files now builds the share and File Provider extensions, `docs/dev/eri-files-ios-provider.md`).
- A share that was shown and closed without choosing a folder leaves its copy in `shared-in/` until it is a week old.
- No OCR or text layer in the PDF (the server pipeline reads the file after upload).
- No curl or glare correction on Android.
- The loupe, the fine-adjust panel and the capture guidance (below) are compiled, linted and tested only where pure; their feel and the TalkBack reading order were not tried on a phone.
- French strings: the module only has English and Italian so far; both are provided.
