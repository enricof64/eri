# Replacing pymupdf, ebooklib and extract-msg: benchmark

Three dependencies would have made the published `eri-brain-ingest` and
`eri-rag-api` images (A)GPL: `pymupdf` (AGPL-3.0, PDF), `ebooklib`
(AGPL-3.0, EPUB) and `extract-msg` (GPL-3.0, Outlook `.msg`). The rule was **no
quality loss**. A replacement went in only where it measured equal or better on
real documents. This page has the numbers. The code is in
[`eri-brain-ingest/extractors/`](../../eri-brain-ingest/extractors/) and the scripts are in
[`tools/`](tools/).

| Format | Before | Now (default image) | Verdict |
|---|---|---|---|
| PDF | pymupdf `page.get_text()` + `get_pixmap(dpi=150)` for OCR | **PDFium** via `pypdfium2` (Apache-2.0/BSD-3), with gaps between text objects handled, a per-page **pdfminer.six** (MIT) fallback for mis-decoded fonts, and shared cleaning (ligatures, line-end hyphenation) | Equal or better on text and OCR rendering, a tie on retrieval, about 4× slower (still ms/page) |
| EPUB | ebooklib, manifest order, `get_text()` without separators | `zipfile` + OPF **spine** order + BeautifulSoup, with block-level separators | Better: same words, no glued words, correct reading order |
| `.msg` | extract-msg | **olefile** (BSD-2) + `compressed-rtf` (MIT) + striprtf | Equal or better on every sample; adds Cc and Date; no crashes |

`eri-rag-api` listed `pymupdf` in its requirements without importing it. It
was simply removed.

pymupdf and extract-msg are still available as **opt-in extras**, never in the
published image: build with `--build-arg INGEST_EXTRAS="pymupdf extract-msg"`
and set `PDF_TEXT_ENGINE=pymupdf` / `MSG_ENGINE=extract-msg`. Such an image is
AGPL/GPL as a whole. They are not picked automatically, because nowhere did they
measure better than the default.

---

## 1. PDF

### Sample

A stratified sample of several dozen real-world PDFs of mixed types, the kind
the ingest reads from a file-sync source (Paperless documents arrive as
Paperless's own OCR text, not as PDFs): statements and invoices, contracts and
correspondence, reports, slides and two-column papers. It includes scans that
take the OCR path, documents with multi-column pages, Italian, French and
English text, tables, forms, and an OCR'd scan whose text layer is garbage.
File names and contents stay private; documents are `d00…d47` below.

Plus **9 ground-truth fixtures**, committed in
[`eri-brain-ingest/fixtures/`](../../eri-brain-ingest/fixtures/): LibreOffice exports of
Italian prose, a two-column article and a table, and reportlab drawings of a
form, slide badges («1» + «Plan» as two text objects 1.5 pt apart), an OCR'd
scan (image + invisible text), rotated text, hard hyphenation and ligature
glyphs.

### Ground truth (fixtures)

Similarity to the true text / word F1 / reading order (1.0 = perfect):

| fixture | pymupdf | pypdfium2 (raw) | **new default** | pypdf | pdfminer.six |
|---|---|---|---|---|---|
| prose_it (accents) | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 |
| twocol | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 |
| table | 0.998/0.978/0.95 | 0.998/0.978/0.95 | 0.998/0.978/0.95 | 0.998/0.978/0.95 | 0.555/0.978/0.18 |
| form | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 |
| slide badges | 0.981/**0.667**/0.00 | 0.981/0.667/0.00 | **1.000/1.000/1.00** | 1.000/1.000/1.00 | 0.981/0.667/0.00 |
| scan + OCR layer | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 |
| rotated | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 0.686/0.273/0.50 |
| hyphenation | 0.983/**0.800**/0.53 | 0.991/0.800/0.53 | **1.000/1.000/1.00** | 0.983/0.800/0.53 | 0.983/0.800/0.53 |
| ligatures¹ | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 | 1.000/1.000/1.00 |
| **mean** | 0.996/0.938/0.83 | 0.997/0.938/0.83 | **1.000/0.998/0.99** | 0.998/0.975/0.94 | 0.912/0.857/0.69 |

¹ The scorer NFKC-normalises both sides, so this row does not show that pymupdf
outputs `ﬁ` as one character; the real-sample table below counts it.

### Real sample

There is no ground truth for the sampled documents. Agreement is therefore
measured against pymupdf (the incumbent) and against the **consensus** of the
four independent engines (pymupdf, PDFium, pypdf, pdfminer). *noise* is the
share of an output's words that no other engine produced. *missing* is the
share of words that at least three other engines found but this output lacks.
*glued* counts words that exist nowhere else but split into two words found
elsewhere («1Plan», a heading glued to an author name).

| | pymupdf (production) | pypdfium2 raw | **new default** | pypdf | pdfminer.six |
|---|---|---|---|---|---|
| errors / page count matches | 0 / 48 | 0 / 48 | 0 / 48 | 0 / 48 | 0 / 48 |
| word F1 vs pymupdf (mean, text docs) | 1 | 0.980 | 0.983 | 0.936 | 0.970 |
| reading order vs pymupdf, all / multi-column pages | 1 / 1 | 0.9999 / 0.9999 | 0.997 / 0.9999 | 1.0 / 1.0 | 0.920 / **0.809** |
| noise (lower = better) | 0.0066 | 0.0065 | **0.0035** | 0.0279 | 0.0100 |
| missing (lower = better) | 0.0027 | 0.0035 | **0.0019** | 0.0507 | 0.0201 |
| glued words | 110 | 151 | **64** | 574 | 67 |
| accented letters (àèéìòù…) | 2184 | 2176 | **2184** | 2171 | 2180 |
| ligature characters left (`ﬁ`, `ﬂ`…) | 399 | 0 | **0** | 403 | 403 |
| unjoined line-end hyphens (`rendi-⏎conto`) | 390 | 16² | **66** | 324 | 387 |
| control characters | 126 | 468² | **66** | 6 | 0 |
| scans sent to OCR (same 8 docs for all) | 8 | 8 | 8 | 8 | 8 |
| time, 501 pages | 0.65 s | 0.49 s | 1.5–2.0 s | 6.8 s | 14.9 s |
| peak RSS of the process | 85 MB | 55 MB | 80 MB | 75 MB | 92 MB |

² Raw PDFium marks line-end hyphens with U+0002, which hides them from this
count. The new default turns them back into a hyphen and re-joins the word.

On an 804-page text-heavy manual (GNU Emacs, 2.6 M characters) pymupdf takes
0.9–1.1 s and the new default 4–6 s (Python walks the characters wherever two
text objects meet). For a background ingest that also runs auto-tagging and
embeddings on every document, this does not matter.

What was found while getting there, and is fixed in the default:

* **Fonts decoded as Mac Roman.** On one invoice PDFium decoded a TrueType font
  without `/Encoding` as Mac Roman («dÈtails», «rËglement»). pymupdf and
  pdfminer read it correctly. The pattern (an accented capital between two
  lower-case letters) appeared on no page of any other engine. Such a page is
  re-read with pdfminer.six. With that, the accent count matches pymupdf exactly
  (2184).
* **Adjacent text objects without a space.** Numbered badges, table cells and
  chart labels came out glued from PDFium («1Plan», «2017leading»), and pymupdf
  glues the slide fixture too. A space is now added where a new text object
  starts after a visible gap. Letter-spaced headings («a r t i c l e  i n f o»,
  one glyph per object) are left alone. pymupdf splits those; PDFium and the
  default read «article info».
* **Shared cleaning for every engine** (pymupdf too, if opted in): ligatures
  expanded, words hyphenated across a line re-joined (only lower-case halves;
  «Saint-Vallier-⏎de-Thiey» stays), and every page ends with a line break.
* Where PDFium beats pymupdf: a bank statement where pymupdf returned every
  word fragment on its own line («vo⏎tre») has word F1 0.50 between the two;
  PDFium agrees with pdfminer there (0.78) and pymupdf is the outlier. On page 6
  of another document pymupdf missed a third of the text that the other three
  engines found.

Rejected alternatives:

* **pdfminer.six alone**: layout analysis reorders text. On multi-column pages
  it agrees with pymupdf on reading order only 0.81, it reads tables by columns
  (fixture order 0.18), it read nothing on the first two pages of one document,
  and it is 23× slower.
* **pypdf alone**: word F1 0.936, 5% of the consensus words missing, 574 glued
  words.

### OCR path (scans)

15 pages from the 8 scanned documents were rendered at 150 dpi by pymupdf and
by PDFium and sent to the production `ocr-proxy`:

| | pymupdf render | PDFium render |
|---|---|---|
| OCR words | 6635 | 6638 |
| mean OCR confidence | 0.9831 | 0.9815 |
| OCR text agreement between the two (word F1) | 0.990 mean, 0.951 min | |
| render time per page | 0.14 s | 0.19 s |

Equivalent. The OCR model costs seconds per page, so the render time does not
show.

### Retrieval: the downstream metric

Each extractor's text of the 40 non-scanned documents was indexed into a
**scratch copy of the production `eri-rag-api`**: same image, same chunker,
same bge-m3 embeddings, same hybrid FTS + vector + reranker search, but a
throw-away pgvector, so no production index was touched. A local LLM
paraphrased 200 random 35-word passages (taken half from each output) into
search queries of up to 12 words. A query counts as a hit when a returned chunk
of the right document contains at least half of the passage's words.

| | chunk hit@1 | chunk hit@5 | chunk hit@10 | MRR@10 | doc hit@1 | doc hit@5 |
|---|---|---|---|---|---|---|
| pymupdf (production), run A | 0.875 | 0.945 | 0.960 | 0.909 | 0.965 | 0.990 |
| pymupdf (production), run B | 0.860 | 0.930 | 0.945 | 0.894 | 0.950 | 0.975 |
| pymupdf, whitespace collapsed only (control) | 0.845 | 0.955 | 0.965 | 0.898 | 0.945 | 0.985 |
| pypdfium2 raw | 0.835 | 0.945 | 0.950 | 0.886 | 0.930 | 0.975 |
| **new default** (run B) | 0.845 | **0.940** | 0.945 | 0.892 | 0.940 | 0.970 |

How to read it:

* The **same index searched twice** moves by 1.5 points (runs A and B). The
  embedding service falls back between GPU and CPU under load, and the reranker
  breaks near-ties differently.
* Collapsing pymupdf's spaces, with **identical words**, costs as much at hit@1
  as switching extractor. hit@1 is sensitive to formatting, not to text quality.
* Paired on the same run (B), the new default beats production on 6 queries and
  loses on 7, almost all 1↔2 swaps between neighbouring chunks. hit@5 is +1
  point and MRR −0.002. That is a tie.
* An earlier version that did not end pages with a line break lost 15 to 5.
  Page boundaries are where the chunker prefers to cut; restoring them closed
  the gap. It is now part of the default, with a test.

A first round of 120 queries (60% threshold, passages from pymupdf only) gave
the same picture: hit@5 0.933 (new) vs 0.925 (pymupdf).

### Other pymupdf uses

| Use | Where | Replacement |
|---|---|---|
| text per page | `extract_pdf` | `extractors.pdf.page_texts` |
| page count | `extract_pdf` | `len(page_texts)` / `len(PdfPages)` |
| page → PNG at 150 dpi for OCR | `extract_pdf` vision fallback | `PdfPages.render_png` (PDFium + Pillow) |
| images, thumbnails, metadata | none in the repository | — |
| `eri-rag-api` | requirement only, never imported | removed |

brain-assist already used `pypdf` (BSD) for chat attachments and is unchanged.

---

## 2. EPUB

13 EPUBs from a private library (long technical textbooks), 1.67 M words.

| | ebooklib | **zipfile + spine** |
|---|---|---|
| words | 1,668,092 | 1,668,272 |
| word F1 old vs new (worst book) | | 0.9992 |
| words only in ebooklib's output | 178 | |
| …of which glued pairs (a heading glued to the next word, a currency glued to a number) | **115 glued** | **2 glued** |
| content documents read | 615 | 615 |
| reading order | manifest order | **spine order** (the order the reader shows) |
| errors | 0 | 0 |
| time, 13 books | 5.6 s | 7.6 s |

Every word that disappeared was a pair ebooklib had glued (`get_text()` without
separators across `<td>`, `<p>`, `<li>`), and every word that appeared is one of
the two halves. In every book the manifest order differed from the spine (on
the first book, the navigation page ended up first instead of after the
copyright page). `<title>` is kept as ebooklib did. Tests build EPUBs with a
nested nav TOC outside the spine, NCX, images, a non-linear notes file,
`%20`/`../` hrefs, EPUB 2 without nav, a missing `container.xml`, a broken
chapter, and a zip bomb (refused above 256 MB uncompressed).

## 3. Outlook `.msg`

There is no `.msg` in the sample corpus. The test set is the 13 public samples
of the extract-msg, msg_parser and ruby-msg test suites (Unicode and ANSI
properties, multiple recipients, a delivery report, an attachment-heavy
message, Chinese subject, odd dates), not committed here.

| | extract-msg 0.56 | **olefile** |
|---|---|---|
| failures | 1 (`UnicodeDecodeError` on a gb2312 header) | 0 |
| words of extract-msg's output missing from olefile's | — | 0 (only «None» from `To: asdf <None>` and a repeated address) |
| Cc line | never | 6 messages |
| sent date | never | 12 messages |
| NUL padding left in subject/sender | 4 messages | 0 |
| sender address when only `PR_SENDER_EMAIL` exists | no («TripleNickel») | yes («TripleNickel <…@mapi32.net>») |
| time per message | 1–260 ms | 0–3 ms |

The body comes from plain text, else HTML (BeautifulSoup), else compressed RTF
(`compressed-rtf` + striprtf). Three synthetic fixtures (Unicode with To/Cc/Date,
cp1252 with an HTML-only body, RTF-only body) are committed and tested.
extract-msg remains an opt-in extra (`MSG_ENGINE=extract-msg`). If it is
requested but not installed, the olefile reader is used with a warning.

---

## Reproduce

[`tools/`](tools/) holds the scripts. They import `eri-brain-ingest/extractors/`,
and the reference engines must be installed alongside (`pymupdf`, `pypdf`,
`ebooklib`, `extract-msg`, `rapidfuzz`, `reportlab`; for measuring only, not
shipped):

```
python extract.py <pymupdf|pypdfium2|ship|pypdf|pdfminer> <pdfdir> out/<lib>.json
python mkclean.py out pymupdf,pypdfium2,pypdf,pdfminer      # *_c = same cleaning
REF=pymupdf_c VOTERS=pymupdf_c,pypdfium2_c,pypdf_c,pdfminer_c \
  python compare.py out <pdfdir> pymupdf,pypdfium2,ship,pypdf,pdfminer
python gt.py outfx <fixtures> pymupdf,pypdfium2,ship,pypdf,pdfminer
python render.py                      # needs ocr-proxy; OCR=http://...
python retrieval.py ingest|queries|search   # scratch eri-rag-api, see header
python epubbench.py; python msgbench.py
python gen_docx.py <dir>; python gen_rl.py <dir>; python gen_msg.py <dir>   # fixtures
```

`gen_msg.py` writes the OLE container with extract-msg's `OleWriter`. It is a
one-off fixture generator; the `.msg` files contain only synthetic text and
nothing of extract-msg.
