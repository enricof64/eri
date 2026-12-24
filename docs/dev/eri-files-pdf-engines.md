# ERI Files: PDF engines compared (S1 spike, 2026-12-21)

**Nothing is decided here.** This page lists what was measured and what was not, for the owner's decision. The app draws a PDF
through one interface (`PdfEngine` and `PdfDocument` in `:core:filesui`), so changing the engine touches no screen.

S1 ships the **platform renderer** (Android `PdfRenderer`, no dependency) behind that interface.

## What was measured

Archives were downloaded from the public Maven repositories and their native libraries read (compressed size is what an APK
carries). Sizes are for **one ABI, arm64-v8a**; an APK without ABI splits carries four ABIs (a bundle ships one).

| | Platform `PdfRenderer` | PDFium (`io.legere:pdfiumandroid` 3.0.4-alpha01; stable line 2.0.3) | MuPDF (`com.artifex.mupdf:fitz` 1.28.5) |
|---|---|---|---|
| Native code added, arm64-v8a, compressed | 0 | **2.5 MB** (`libpdfium.so` 2.4 MB + the JNI glue 0.14 MB) | **5.4 MB** (`libmupdf_java.so`) |
| Uncompressed, arm64-v8a | 0 | 5.1 MB | 10.4 MB |
| Library file, all four ABIs | 0 | 9.8 MB | 21.6 MB |
| Licence | Android platform | Apache-2.0 (wrapper); PDFium itself is permissively licensed | **AGPL-3.0** (a commercial licence exists for others) |
| Licence fit with ERI (MPL-2.0) | yes | yes | **conflict to resolve**: the AGPL applies to the combined app, which is stricter than ERI's MPL-2.0 (file-level copyleft); a commercial licence or a separate process would be needed |
| Pages as pictures | yes | yes | yes |
| Text selection, live search | no (an extension API exists only on the newest Android versions) | text layer available; the viewer is ours to build | text layer and search available; the viewer is ours to build |
| Annotations, forms, signing | no | forms and annotations to be checked in the wrapper | annotations and forms in the library |
| Maturity of the Android binding | the platform | the line published as stable is 2.0.3; the newest is an alpha | vendor-maintained, current |

## What was NOT measured

- **Speed and memory** on a real phone, large files, a file with 500 pages: there is no device on this machine.
- Whether the native libraries are **aligned for 16 KB pages** (no ELF tool here).
- The tracker report of the dependencies and an exact APK delta (the dependency was not added to the build: the verification
  metadata of the project is regenerated on the Mac).
- Behaviour on a damaged, encrypted or very large file with each engine.

## Reading

- The platform renderer is enough to **read**; it cannot select text, search or annotate. It is what S1 ships.
- PDFium costs about half of MuPDF in size and has a licence with no obligations beyond a notice. Its binding line is younger.
- MuPDF is the richest and the largest, and it carries the AGPL. ERI is MPL-2.0, so linking MuPDF into the app would pull the
  whole combined app under the AGPL (or require MuPDF's commercial licence): not a drop-in choice, and a licence check of the
  whole APK is needed before any adoption.
- The plan's "complete PDF" level (annotate, forms, search, sign) needs PDFium or MuPDF. The step that adds one is a separate
  PR with its own size, licence and 16 KB check.
