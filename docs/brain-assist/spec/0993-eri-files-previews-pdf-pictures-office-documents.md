## 993. ERI Files previews: PDF in the browser, more picture formats, read-only Office viewer (2026-12-20, branch `feat/eri-files-f2b`)

**Implemented (F2b), stacked on F2 (`docs/dev/eri-files.md`, "F2: browsing").** Everything here is read-only viewing of files
that are hostile by default. The rules of F2 hold unchanged: input size caps, bounded workers (one shared semaphore for
pictures AND documents), output never the user's bytes, `nosniff` + `CSP: sandbox; default-src 'none'`, authorization per
`(space, uid)` after `locate` (another space's id is 404). Code: `rust/bins/eri-files-server/src/preview/` (Office),
`media.rs` (pictures), `eri-brain-dashboard/js/files/{pdf,office}.js` and `vendor/pdfjs/` (web).

### 993.1 PDF: vendored pdf.js in the browser, not a server renderer

| Option | Verdict |
|---|---|
| **pdf.js 6.5.438 (Apache-2.0), vendored, drawn client-side** | **Chosen.** The server never decodes a PDF: it only serves `/content` (attachment, `nosniff`). A bug in PDF parsing hurts the sandbox of one tab, not the file server that holds every space |
| A Rust PDF crate (`pdf`, `lopdf`, `pdfium-render`) | `pdf`/`lopdf` do not render; `pdfium-render` binds the C++ PDFium (BSD-3 + a native library to ship per arch) and runs inside the server process: the exact risk we avoid |
| `pdftoppm`/poppler subprocess | GPL, a C++ parser of hostile input next to the data; would need its own sandbox image. Not now |

How pdf.js is held (details and checksums in `vendor/README.md`): the **legacy** build (the modern 6.x needs `Uint8Array.toHex`,
Chrome 140 / Safari 18.2; the legacy one polyfills it); scripting and XFA off; no text or annotation layer (the page is a canvas:
nothing in a PDF is clickable); glyphs painted as paths (`disableFontFace`), no system fonts; `useWasm:false` because the CSP has no
`wasm-unsafe-eval`, the JBIG2 and JPEG 2000 decoders are the pure-JS fallbacks `import()`ed from our own `vendor/pdfjs/wasm/`; the
worker is the same-origin file (`worker-src 'self'`); the bytes are fetched by the page (abort signal, 60 MB cap for the viewer, 12 MB
for a thumbnail, a lying `Content-Length` does not lift the cap) and handed to pdf.js as an array, so pdf.js fetches nothing itself;
a page is at most 16 megapixels. The 2024 pdf.js code-execution bug (CVE-2024-4367, https://github.com/advisories/GHSA-wgrm-67xf-hhpq) is patched in `pdfjs-dist` 4.2.67; 6.5.438 is far above it, and `isEvalSupported:false` is passed anyway. The vendored files contain no `eval(` and no `new Function(` call; the single `Function("return this")()` is core-js's last-resort `globalThis` lookup behind four other checks, never reached in a browser, and under our CSP it would throw rather than run (grepped when vendored, and asserted by `tests/files-preview.test.mjs`, which scans `vendor/pdfjs/`; `security-static.test.mjs` only covers `js/`). Preview: first page, previous/next (buttons, PageUp/PageDown, arrows).
Thumbnails: page 1, **made lazily by the visible rows, one at a time**, as a JPEG object URL.
**Not supported:** forms, links, comments, layers, attachments; non-embedded CJK or base-14 fonts fall back to a default face (no cmaps or
standard fonts vendored: ~2 MB saved); encrypted PDFs (no password prompt); very slow pages are not interrupted by the server (they cost
the tab, not the host). **Not exercised in a real browser by CI** (no browser in the build image): the vendored library is loaded and
queried in node (page count, text), the helpers are unit-tested; a human must open one PDF after deploy.

### 993.2 Pictures: what decodes, what does not

Pure-Rust decoders only, through the same `image` crate and the same limits (<= 40 MiB input, <= 50 MP from the header, 256 MiB
allocation): **GIF (first frame only), TIFF (first page), BMP** join JPEG/PNG/WebP. New transitive crates are `gif`, `tiff`, `weezl`,
`fax`, `half`, `color_quant` (MIT or Apache-2.0; rows in `THIRD_PARTY_NOTICES.md`). Output is still a re-encoded JPEG.
**Not supported, deliberately:**

| Format | Why not |
|---|---|
| **HEIC/HEIF** | no mature pure-Rust HEVC decoder. libheif is LGPL (https://raw.githubusercontent.com/strukturag/libheif/master/COPYING, LGPL-3 text) and its default HEVC decoder libde265 is LGPL too (https://raw.githubusercontent.com/strukturag/libde265/master/COPYING); linking it into the Apache/MPL binary is a licence question we do not take on, and HEVC carries patent pools (royalty terms vary by jurisdiction). A sandboxed converter container is possible later (it must live in its own image, Dockerfile and `images.json` entry) and is the recommended way if phone photos matter: until then a HEIC file is listed with its icon and can be downloaded |
| **AVIF** | the `image` AVIF decoder needs `dav1d` (C, BSD-2-Clause per https://github.com/videolan/dav1d, but a native build dependency on every arch); pure-Rust `rav1d` exists but is not wired into `image`. Same container route if needed |
| RAW/DNG, ICO, SVG, animated frames beyond the first | RAW needs per-camera decoders; SVG is never rendered or passed through (script risk); animation is not a thumbnail |
| Old binary Office (doc, xls, ppt) | OLE2 parsers are the historical source of document exploits; Apache POI (Java) is the reference but not worth a JVM here. Download or convert with LibreOffice |

### 993.3 Office viewer (docx, xlsx, pptx, odt, ods, odp; docm/xlsm/pptm read as their macro-free body)

`GET .../preview` answers `application/json` with `X-Preview-Kind: office`: `{format, truncated, blocks:[heading|para|item|table|image]}`.
Sheets are `table` blocks with a `name`. **The server sends no HTML, no style, no link and no picture** (a picture is a placeholder);
the page draws it with `escHtml` (`js/files/office.js`), so there is nothing to sanitise and `ui-lint` holds by construction.
We wrote the parser ourselves over `zip` (MIT, `deflate-flate2` only) and `quick-xml` (MIT) instead of taking `calamine`/`docx-rs`
because the budgets must live INSIDE the parse loop (a synchronous parse cannot be killed from outside), and one small reader covers
all six formats. Bounds: package <= 25 MiB, <= 4000 entries, each part inflated through `take` (<= 32 MiB real bytes, <= 96 MiB in
total, declared/compressed ratio <= 1000, encrypted entries refused), <= 3 M XML events, 8 s wall clock and the cancel flag every 256
events, <= 400,000 characters, 4000 blocks, **200 rows x 40 columns** per sheet, 8 sheets, 60 slides, 500 characters per cell; a
**DOCTYPE is refused outright** (no entity can be defined; only the five predefined ones and numeric references expand); empty
trailing cells/rows of a sheet (an ODS may declare a million) are never built. The only parts ever opened are named in the code (main
document, relationships, shared strings, sheets, slides, `content.xml`); `vbaProject.bin`, OLE objects, external relationships,
headers, footers, notes, comments and tracked deletions are never read. A cap that is hit returns what was read with `truncated: true`.
**Not shown:** formatting, fonts, page layout, charts, equations, footnotes, headers/footers, number formats (a date is its serial
number), formulas (the cached value), hidden sheets, speaker notes. Markdown and text previews are unchanged.

### 993.4 Later: editing documents (design note, nothing built)

Principle: a document editor is a separate service that edits **through ERI Files' own commit path**; the browser never gets a writable
path to the volume.

1. **WOPI host in `eri-files-server`.** The WOPI protocol is the host contract of Microsoft 365 for the web and is also spoken by
   Collabora Online and, in its paid editions, ONLYOFFICE; a host implements only the operations a given client needs
   (https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/rest/). Map: `CheckFileInfo` -> item meta + a per-(user,
   space, item) short-lived token; `GetFile` -> `serve_file`; `PutFile` -> `commit_put` with `X-WOPI-Lock` = our lock table and the base revision
   (so a stale save is 409, never an overwrite); locks reuse F4's lock work. Tokens are minted per open, bound to one item and one user.
2. **Editor candidates.** *Collabora Online* (LibreOffice-based; the source file header in https://raw.githubusercontent.com/CollaboraOnline/online/main/COPYING is MPL-2.0; whether a free "CODE" build
   and the supported commercial build differ in terms was NOT verified: the vendor pages were unreachable from this host, check before choosing) is the natural fit: self-hosted container, WOPI-native, ODF-first. *ONLYOFFICE Docs* Community is
   AGPL-3.0, "up to 20" users recommended, WOPI described for the Enterprise/Developer admin panel (https://github.com/ONLYOFFICE/DocumentServer):
   AGPL is not compatible with shipping inside ERI's MPL images, so it would only ever run as a separate, user-installed service.
   An embedded JS editor is the alternative for plain text/Markdown (already possible) and for sheets (see SheetJS below), not for docx.
3. **Isolation.** The editor container gets no volume mount and no network path except to the WOPI endpoint; it runs per-document
   (Collabora's own jail) and its output lands only through `PutFile`. A conversion-only mode (LibreOffice headless `--convert-to pdf`) can later feed the viewer and the RAG with a rendition (`.eri/renditions/`), still as a throwaway container with `--network none`.
4. **Order of work:** WOPI host + lock/revision semantics first (testable with a stub client), then one editor behind a compose profile,
   then thumbnails of Office files from the rendition.

**Survey of open-source parsers/format projects (licence as stated on each project's page, read 2026-12-20):**

| Project | Language | Licence | Use for ERI |
|---|---|---|---|
| calamine (https://github.com/tafia/calamine) | Rust | MIT | read-only xls/xlsx/xlsm/xlsb/ods; the best candidate if a full sheet reader (dates, number formats) is wanted later; we kept our bounded reader for the viewer |
| docx-rs (https://github.com/bokuweb/docx-rs) | Rust | MIT | read AND write docx; "support is not exhaustive"; candidate for generating documents (not parsing hostile ones) |
| Open XML SDK (https://github.com/dotnet/Open-XML-SDK) | C# | MIT | the reference OOXML model (Microsoft/.NET Foundation); useful as a spec oracle in tests, not as a runtime here |
| Apache POI (https://poi.apache.org/) | Java | Apache-2.0 (ASF) | the only mature OLE2 (doc/xls/ppt) reader plus OOXML; heavy (JVM); only for a conversion sidecar |
| mammoth.js (https://github.com/mwilliamson/mammoth.js) | JS | BSD-2-Clause | docx -> semantic HTML; its own README says it does not sanitise and must not be fed untrusted files unguarded: confirms our choice of JSON + escaping |
| SheetJS CE (https://github.com/SheetJS/sheetjs) | JS | Apache-2.0 | browser-side sheet parse/edit; an option for an embedded sheet editor |
| pandoc (https://github.com/jgm/pandoc) | Haskell | GPL-2.0-or-later | reads docx/odt/pptx/xlsx; GPL: only as an external, user-installed tool, never linked or shipped |
| LibreOffice (conversion) | C++ | mixed copyleft (its README says "based on copyleft licenses"; the repository's COPYING file is the GPL-3 text, https://github.com/LibreOffice/core): never linked | the converter of last resort for everything above, in a throwaway container; Collabora Online is built on it |

### 993.5 What is verified and what is not

Rust: 10 HTTP tests (`tests/f2b.rs`: formats, first GIF frame, header-declared bombs, docx/xlsx/pptx/odt/ods/odp, DOCTYPE refusal,
200 MB zip bomb, 200,000-paragraph truncation, cross-space 404 for every route, 304 without a parse, worker bound, PDF left to the
browser) plus unit tests; node: 8 tests (escaping, caps, vendored pdf.js opens a PDF and extracts its text). **Not verified:** drawing a
page on a real canvas in a real browser; HEIC/AVIF (unsupported by design).
