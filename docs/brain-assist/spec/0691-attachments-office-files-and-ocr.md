## 691. Attachments: Word/Excel/PowerPoint/OpenDocument/RTF/e-mail and OCR of scans (2026-11-27, branch `feat/attachments-office-ocr`)

Audit point 8. Until now an attached `.docx`/`.xlsx`/`.pptx` reached the model as a
name and a size (`kind = other`), an RTF as raw control words, an `.eml` as raw
MIME, and a scanned PDF as an empty text. This section makes `attachments.from_bytes`
read them (it feeds the chat, `convert_file`/`artifact` by id, and the second
opinion `advisor.py`, which passes the already extracted text to the experts), and
makes every failure **explicit**: the model is told «I could NOT read it: <reason>»,
never left with a silent empty file. NOT done, on purpose: legacy binary `.doc/.xls/.ppt`
(reported as unreadable with the advice to re-save as OOXML/PDF), formulas, macros,
embedded images/charts, comments and tracked changes, headers/footers/footnotes,
password-protected files, an OCR page cap above 10, lazy reading of later pages
(`PDF_MAX_PAGES = 30` is unchanged).

### 691.1 Contract

**New module `assist/office_text.py`** (standard library only: `zipfile`, `xml.etree`,
`email`; **no new dependency**, so nothing changes in the image or in the Python 3.14 CI).
`read(mime, raw, limit) -> (text, truncated)` or `Unreadable(reason)`.

| Type (sniffed from bytes + extension) | What is extracted |
|---|---|
| `.docx` | body paragraphs and tables in document order (cells joined by ` \| `), tabs and line breaks; deleted text excluded |
| `.xlsx` | per sheet `## Sheet «name»` (hidden marked), cell **values** (shared/inline strings, numbers as stored, booleans; never formulas), sparse columns kept in place; dates appear as the stored serial number |
| `.pptx` | `## Slide N` in presentation order: text of shapes, tables, and the **speaker notes** (body placeholder only) |
| `.odt/.ods/.odp` | `content.xml`: headings, paragraphs, tables (sheets with `## Sheet`), slides |
| `.rtf` | text, `\uN` and `\'hh` escapes, tables; font/colour/style/info/picture destinations dropped |
| `.eml` | From/To/Cc/Date/Subject, body (plain, else html stripped), names of attachments |
| `.doc/.xls/.ppt` (OLE), `.zip`, audio/video, other binary | not read: `read_note` says why |

Limits (module constants): 4000 zip members, 40 MB decompressed per XML part and 120 MB per
file, checked on the zip directory AND while reading; XML with `DOCTYPE`/`ENTITY` is refused (no
entity expansion); a password-protected archive is refused; spreadsheets show at most **300 rows
× 40 columns per sheet** and 20 sheets (rows counted up to 200,000), slides at most 200; the text
stops at `FILE_TEXT_KEEP_CHARS`. Every cut is declared in the text («[sheet truncated: first 300
rows with data shown out of N]», «[columns beyond the 40th not shown]») and, for the character
cap, by the existing `[truncated: …]` marker plus `TRUNC_RULE`. No macro is ever run, no network,
nothing is written to disk. Any unexpected exception becomes `Unreadable` (a hostile file never
becomes a 500).

**New module `assist/attach_ocr.py`**: client of the existing `ocr-proxy` (`POST <OCR_PROXY_URL>/ocr`,
body = file bytes, header `X-Filename: name.ext`, answer `{text, ocr_engine, ocr_confidence}`),
the same `OCR_PROXY_URL` that already feeds the «OCR documenti» row of `/v1/integrations` (§107).

- **Flag `ATTACHMENT_OCR`**: `auto` (default: on iff `OCR_PROXY_URL` is set), `on` (same; a missing
  URL is reported), `off`. The URL is operator configuration, never taken from a request: files go
  only to the service the operator named (internal network, no redirects followed).
- When OCR runs: only for a **PDF without a text layer** (average under `ATTACHMENT_OCR_MIN_CHARS`
  = 25 characters per page over the pages read) and for an **image the model cannot view itself**
  (HEIC, GIF, undecodable); a viewable image goes to the model as an image as before, never to OCR.
- Limits: `ATTACHMENT_OCR_MAX_PAGES` (10, the proxy's own cap; the PDF is cut to those pages
  before sending, so time and the proxy's cap are ours) and `ATTACHMENT_OCR_TIMEOUT_S` (240, whole
  call, connect 5 s). The OCR text replaces the (shorter) selectable text.
- Output: the text is DATA, like every extraction: it goes through `wrap_untrusted` in `turn_block`.
  The provenance sits **outside** the untrusted block, in `Attachment.notes` (trusted, built by the
  server): «Text obtained by OCR (engine, confidence) … pages 1–N of M: it may contain recognition
  errors, especially in numbers, dates, names and amounts». Pages beyond the cap mark the text
  truncated (the standard pages marker + `TRUNC_RULE`).
- Failure (not configured, off, unreachable, timeout, HTTP error, invalid answer, no text found):
  `Attachment.read_note = "scanned PDF (no selectable text) and OCR unavailable: <reason>"`; if there
  was a little selectable text, it is kept and a note says scanned pages may be missing.

**`Attachment`** gains `read_note` (why nothing was read) and `notes` (how the text was obtained /
what is missing). `kind` values are unchanged (`image|pdf|text|other`; RTF and e-mail stay `text`,
Office files stay `other`: the apps and `KINDS` are untouched). `from_bytes(..., ocr=True)` can skip
OCR. `turn_block` prints, for a file with no text and a `read_note` (or an unreadable PDF), a line
outside the untrusted block: «[«name»: I could NOT read the content: <reason>. … Do not invent its
content: tell the user plainly that you could not read it and why.]». The second opinion
(`advisor.py`) shows the same reason to the experts («content NOT read: …») instead of «content not
available». `browser_download` now runs `from_bytes` in a thread (OCR can take seconds).

**Deploy**: no compose change is required for the code; to turn OCR on, `OCR_PROXY_URL` must reach
brain-assist (the compose already forwards it, empty by default) and the container must be on the
network of `ocr-proxy` (`eri-ai`). Until then scanned PDFs get the explicit «OCR is not configured on
this server».

### 691.2 Tests and what is verified

`brain-assist/tests/test_attachments_office_ocr.py` (files built in memory with `zipfile`, no real
document; the OCR service is a monkeypatched `httpx.post`, no network): docx order/tables/untrusted
wrap/truncation/corrupt/empty, XML entity bomb, oversized member, too many members, encrypted
archive, xlsx values-not-formulas/sparse columns/hidden sheet/row-and-column limits, pptx order +
tables + notes, odt/ods (incl. a 900,000-row repeat), rtf, eml (base64 body, attachment names), legacy
OLE and zip messages, PDF with text (OCR not called), scanned PDF → OCR with `X-Filename`, page cap
applied before sending, seven failure modes all producing a visible reason, `ocr=False`, viewable
image skips OCR, GIF uses OCR.

NOT verified: a call to the real `ocr-proxy`/`paddle-ocr` (not reachable from the build environment);
OCR on a real scan; real Word/Excel/PowerPoint files produced by Microsoft Office/LibreOffice
(only minimal synthetic ones), in particular spreadsheets with date styles (shown as serial numbers)
and Word files with text boxes or content controls inside shapes.
