## 695. read_url reads long pages in pages (2026-11-27, branch `feat/read-url-pages`)

Audit of 2026-11-27, item 7. `read_url` returned a fixed 3800 characters: «summarise
this article» worked on a tenth of the page. Now the model can read on, page by
page. Not done on purpose: raising the page size (it stays 3800: the tool result
cap is 6000 and a page is the same cost as before, voice included); more text
per call. More external text per turn is more injection surface, and item 9 (taint
in interactive turns) is NOT done here.

### 695.1 Contract

- `read_url(url, offset?)`. `offset` is an integer character position in the
  extracted text (title + body), default 0. A missing, negative or non-numeric
  offset reads from 0.
- A page is about 3800 characters, cut at a line or word boundary when one is
  within the last 300 characters. The data block holds only page text.
- When text is left, OUR line follows the block (outside it, never page text):
  `[Characters S-E of T. To continue: read_url url="<url>" offset=E]`. On a later
  page that is the last one: `[Characters S-E of T: end of the page.]`. A page that
  fits has no line, as before (the old ellipsis at the cut is gone, the line replaces it).
- `offset` at or past the end: a short error saying the length.
- The source `[n]` is the same on every page of one URL (`add_web` dedupes).
- Schema: description shortened and with one example (a 27B model reads it every
  turn); `offset` is a plain integer with a 3-word description. The description is
  part of the cached prefix: it changes ONCE with this release, then stays stable
  (the personal-prompts golden is regenerated).

### 695.2 Tests and what is verified

`tests/test_read_url_pages.py`: chaining pages by the printed offsets reads the whole
text with no gap or repeat (only the newline the block trims at an edge), footer
numbers, short page unchanged, past-the-end and junk offsets, schema size.
`test_citations_thinking.py` (block shape, injection) unchanged and green.
NOT verified: how a real 27B model uses the offset (suggest watching `read_url`
calls with `offset` in the traces for a week).
