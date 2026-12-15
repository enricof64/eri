## 939. In-app preview of Word, Excel, PowerPoint, images and text in the artifact card (2026-12-14, branch `feat/artifact-doc-previews`, stacked on §938)

§938 draws the pages of a PDF inside the card. The same person wants to read the other common documents in the app too. This section
adds, server side and with no client change, one preview per kind of file, chosen by `artifacts/doc_preview.py::kind_of` from the
sniffed MIME and the file name (§867). Anything not listed keeps the plain file card.

### 939.1 What is shown

| Kind | Files | Preview |
|---|---|---|
| `pdf` | PDF | §938 |
| `office` | doc docx odt rtf, ppt pptx odp, xls ods | converted to PDF by the Gotenberg/LibreOffice service of `convert_file` (`convert/engine.py::office_to_pdf`), then the §938 pages |
| `sheet` | xlsx, csv | a native HTML table per sheet, sheet tabs in pure CSS (radio inputs, no JavaScript), horizontally scrollable, header row sticky |
| `image` | jpeg png webp gif svg | the picture itself, zoomable; heic: the preview the source made when the file was sent (§867), else the card |
| `text` | txt md json yaml log, source code (html, xhtml and xml are active text, §867: never drawn) | the text as source in a wrapped `<pre>` (never rendered as HTML or Markdown) |

**Spreadsheets: native table, not PDF** (checked against both). A spreadsheet printed to PDF is cut into pages by the print area: a wide
sheet becomes several pages of columns, shrunk to unreadable text on a phone, with page headers and breaks that are not in the data. The native
table keeps the grid, scrolls sideways, keeps the first row visible and costs kilobytes instead of a megabyte of page images.
The cost: only cached values are shown (a workbook written by a library that never calculated its formulas has none), and no charts or
formatting. When an xlsx has no cached value at all, or cannot be parsed, it takes the PDF route (LibreOffice recalculates); xls and ods always do.

**Images** go out as the original bytes (base64, one `<img>`) when they are jpeg/png/webp/gif up to `ARTIFACT_PREVIEW_IMAGE_MAX_BYTES`: no
recompression, and the WebView applies the EXIF orientation itself. Larger or unusual rasters are re-encoded once, EXIF rotation applied
(`ImageOps.exif_transpose`), longest side `ARTIFACT_PREVIEW_IMAGE_MAX_PX`, with a one-line note. SVG is only ever an `<img>` (no script runs, nothing loads),
as the `svg` artifact type already does. Zoom is the viewer's pinch.

### 939.2 Where it runs, and what it cannot do

`routes.render_artifact` awaits `doc_preview.prepare(version)` (the conversion needs the server's async HTTP client; xlsx/csv are parsed off the event
loop), then renders `render.document` in a thread. Conversion runs only on the artifact version's own bytes, which passed the attachment gate when they
entered the conversation (§867.2): nothing here reads a file, a URL or bypasses the gate. The converter's own limits are unchanged
(`CONVERT_URL`, `--libreoffice-deny-private-ips`, one conversion at a time); the preview uses a shorter budget. **Not done here:** blocking all
outbound access of the Gotenberg container is an operator network setting (compose), outside this change; the converter was already
used on the person's own files by `convert_file`.

### 939.3 Limits and degradation

| Variable | Default | Meaning |
|---|---|---|
| `ARTIFACT_PREVIEW_CONVERT_TIMEOUT_S` | 45 | Budget of one conversion; past it the card with «too complex». |
| `ARTIFACT_PREVIEW_CONVERT_MAX_INPUT_MB` | 25 | Larger Office files get the card with «too large». |
| `ARTIFACT_PREVIEW_CONVERT_CACHE_MB` | 64 | Converted PDFs kept by content hash (a failure is remembered 60 s). |
| `ARTIFACT_PREVIEW_IMAGE_MAX_BYTES` / `_IMAGE_MAX_PX` | 8000000 / 2400 | Original bytes up to the first; else re-encoded to the second. |
| `ARTIFACT_PREVIEW_TEXT_MAX_CHARS` | 200000 | Text shown; a note says how much was cut. |
| `ARTIFACT_PREVIEW_SHEET_MAX_SHEETS` / `_MAX_ROWS` / `_MAX_COLS` / `_CELL_CHARS` | 20 / 500 / 30 / 120 | Sheets, rows per sheet, columns, characters per cell; each cut is announced («First 500 rows of 12,345»). |
| `ARTIFACT_PREVIEW_SHEET_TIMEOUT_S` | 15 | Parse budget. An xlsx whose parts expand past 200 MB is not parsed. |

PDF-pipeline limits are §938.3. Every failure (converter off, refused, too slow, unreadable image or sheet) is the plain card plus ONE line saying
why, in it/en/fr; nothing ever raises into the route.

### 939.4 Tests and what is verified

`brain-assist/tests/test_doc_preview.py` (20 tests, synthetic files only; the converter is a fake): kinds, native tables with tabs, caps by rows,
columns and cell length and escaping, csv, formulas without cached values taking the PDF route, a zip bomb, conversion once and cached, every
conversion failure, converter off, input ceiling, original image bytes untouched, reduced image with EXIF rotation, SVG without script, undecodable
HEIC, text escaped and capped, a binary named .txt, unknown types, HTML policy (only `data:` images, no script or link). **Not verified:** a real
Gotenberg conversion (no live calls were made), rendering of the tabs and tables in the Android WebView, zoom feel on a phone.
