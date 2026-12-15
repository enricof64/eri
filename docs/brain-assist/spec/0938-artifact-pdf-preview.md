## 938. In-app PDF preview: the whole PDF, page by page, in the artifact card (2026-12-14, branch `feat/artifact-pdf-preview`)

A PDF handed over in the chat (`send_file` §867, `convert_file`, `create_office_file` §435) showed a static card (§81): name, size
and a hint to use Download. The viewer cannot show a PDF itself (`object-src 'none'`, no plugins), so the person could only
download it. The server now rasterises the PDF and puts **every page** into the same card as inline images. No client release is needed:
the Android viewer, the iOS viewer and the web frame already draw `img-src data:`.

### 938.1 What the card shows

`render.document` (type `pdf`, bytes present) keeps the file card (icon, title, size, the hint, the client's Download/Share) and
appends `<div class="pages">` with one `<img src="data:image/jpeg;base64,…">` per page (full width, alt «Page i of N»), pinch-zoomable
in the WebView and scrollable. No script, no link, no external reference are added; the CSP and the WebView policy are unchanged.
The `preview` raster of §867 (first page from Nextcloud/Paperless) is replaced by the real pages when they exist.

**Why inline and not lazy.** The viewer fetches the document once, with the token in the app's HTTP client, and hands the WebView a string
(`ArtifactWebViewPolicy`: the token never enters the WebView, every request but `data:`/`blob:` is refused, `connect-src 'none'`). A page
therefore cannot fetch its own page images as they scroll into view; that needs an app-side channel (as the `map` type has) and an app
release. Until then every page is embedded, and the size is kept bounded by **adapting the quality**, never by dropping pages.

### 938.2 Rendering

pypdfium2 (BSD-3/Apache-2.0 wheel bundling PDFium; **not** MuPDF/PyMuPDF, which is AGPL) in a **child process**
(`artifacts/pdf_raster_worker.py`, `python -s -P`, an environment of only `PATH`/`LANG`/interpreter paths, `RLIMIT_AS` 3 GiB, a hard
timeout of the budget + 5 s, at most two children at once): a crash, hang or memory blow-up on a hostile PDF cannot take brain-assist
down. No form environment is initialised, so no PDF JavaScript runs; nothing is fetched; no OCR. Page width 1000 px, JPEG quality 70.
The bytes are only the artifact version's; they entered the conversation through the attachment gate as before (nothing here reads a file
or bypasses the gate). When the pages left would not fit the byte budget at normal size, a page is drawn at 800/640/520/420 px and lower
quality (a fair share of the remaining budget), so a 300-page document still shows all its pages, smaller.

Result cache: per sha256 of the bytes + settings, in memory, bounded in bytes (LRU), so a version is rasterised once however often the
card opens, and a failure is cached too. A restart is a cold cache; the route renders off the event loop (`asyncio.to_thread`).

### 938.3 Limits (safety ceilings, not the experience)

| Variable | Default | Meaning |
|---|---|---|
| `ARTIFACT_PDF_PREVIEW_PAGES` | 1000 | Ceiling of pages drawn; `0` turns the preview off (the plain card). |
| `ARTIFACT_PDF_PREVIEW_MAX_BYTES` | 32000000 | Ceiling of the HTML; quality adapts before pages are dropped. |
| `ARTIFACT_PDF_PREVIEW_TIMEOUT_S` | 60 | Render budget; past it the pages done so far are shown. |
| `ARTIFACT_PDF_PREVIEW_WIDTH` / `_QUALITY` | 1000 / 70 | Normal page width in px and JPEG quality. |
| `ARTIFACT_PDF_PREVIEW_MAX_INPUT_MB` | 25 | Larger PDFs get the plain card («too large»). |
| `ARTIFACT_PDF_PREVIEW_CACHE_MB` | 96 | Size of the result cache. |

Past a ceiling the note «Pages n of N: the file is very long, download it…» is shown (it/en/fr). Encrypted (password needed), corrupt,
empty, too large, too slow or no library: the plain card plus ONE line saying why (same languages as `PDF_HINT`); never an error screen.

### 938.4 Tests and what is verified

`brain-assist/tests/test_pdf_preview.py` (synthetic PDFs made with Pillow): every page drawn and the card kept, more than 20 pages,
page ceiling, byte ceiling (quality adapts first), corrupt, not-a-PDF, encrypted, too large, off switch, cache reuse and byte bound,
a crashed worker, HTML safety under the viewer policy (only `data:image/jpeg`, no script/link, CSP unchanged), localised texts.
**Not verified on a real device:** pinch-zoom feel, memory use of a 300-page document in the Android WebView (`loadDataWithBaseURL`
of tens of MB), time of the first open of a long PDF. Image impact: the wheel is about 4 MB.
