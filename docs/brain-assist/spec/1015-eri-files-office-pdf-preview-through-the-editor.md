## 1015. ERI Files: page-for-page preview of office documents, made by the editor service (2026-12-30, branch `feat/office-preview`)

**Problem.** Opening a docx, xlsx or pptx in ERI Files showed only a text extraction (spec 993.3): no layout, colours or pictures, and for many files "nothing to read". The person wants to SEE the document, and to press "Edit" for the editor (spec 995 / `docs/dev/eri-files-wopi.md`).

**Decision.** The document editor service that already serves the WOPI host also has a conversion API. ERI Files asks it to convert the file to PDF, keeps the PDF in a cache, and serves it through the existing preview route; the apps draw it with the PDF viewer they already have. The text preview stays as the fallback. The server still never decodes a document or a PDF itself (993.1).

### 1015.1 Route and answers

`GET /v1/files/{space}/items/{uid}/preview?format=pdf` (same read check as every preview, `locate`). Only for `docx xlsx pptx odt ods odp`.

| Answer | When |
|---|---|
| 200 `application/pdf`, `X-Preview-Kind: office-pdf`, `ETag` (the cache key), `nosniff`, `CSP: sandbox` | from the cache or converted now; `If-None-Match` gives 304 |
| 415 `unsupported` | not an office kind; the WOPI host is off; `ERI_FILES_OFFICE_PREVIEW=0`; a `.nobrain` file under `ERI_FILES_WOPI_DENY_NOBRAIN` |
| 413 `too_large` | larger than `ERI_FILES_OFFICE_PREVIEW_MAX_MB` (25) and not cached |
| 503 `busy` | no conversion slot free within 5 s (2 conversions at once) |
| 502 `conversion_failed` | the editor is down, slow (`ERI_FILES_OFFICE_PREVIEW_TIMEOUT_SECS`, 30), refuses, or sends something that is not a PDF |

Every non-200 means "use the text preview": the apps ask for the PDF first and fall back to `GET .../preview` as before. A file that failed is remembered for 5 minutes so flicking through files does not wait the timeout again.

### 1015.2 How the editor gets the file

The converter downloads the document by URL. ERI Files gives it `{ERI_FILES_WOPI_PUBLIC_URL}/wopi/files/{id}/preview-source?access_token=...`: a token minted for this call only (read-only, bound to the person, space and file, valid for the conversion timeout plus 30 s, kept in memory and stored as a SHA-256). The route checks the peer allow-list, the throttle and the token, looks the person's rights up again, and serves the bytes; it does not ask for the editor's `X-WOPI-Proof` (the converter signs nothing). A token of an edit session is refused there. The conversion request carries a neutral title (`preview.<ext>`): the file name never leaves the server. If the editor runs with JWT, `ERI_FILES_OFFICE_PREVIEW_JWT_SECRET` signs the request (HS256, in the body and the `Authorization` header); the secret is never logged.

### 1015.3 Cache

`<volume meta dir>/office-pdf/<2 chars>/<key>.pdf`, written atomically, oldest first above 512 MiB. The key is the content, not the name: `{BLAKE3}-{size}-{ext}` (a file without a hash: `u{uid}-r{content_rev}-{size}-{ext}`). A saved edit is a new content, hence a new entry; identical files share one. The cache is served only after the read check, never by key.

### 1015.4 Apps

The Files preview screen asks for the PDF when the file is an office kind and the platform can draw PDFs; the PDF goes to a cache file and the existing page viewer draws it. The "Edit"/"View" button in the preview bar (spec 995) is unchanged. While waiting, the screen says the preview is being prepared. On any failure the previous text preview appears.

### 1015.5 Not verified here

CI runs the whole flow against a stub converter (fetch of the source by the editor, cache hit, 304, read check, off switch, size cap, dead and lying editors). **Not exercised against a real editor**: the exact JSON the real conversion API accepts or returns (`async:false`, `endConvert`, `fileUrl`), the editor's own refusal of private addresses (an operator must allow the ERI Files address in the editor's request filter), and the JWT variant. A human must open one docx, one xlsx and one pptx after deploy.
