## 928. OCR no-invention check: reference pages, metrics, ingest guard (2026-12-14, branch `docs/doc-ideas`)

**Phase 1 implemented (generator, metrics, CLI with `--fake` backends, tests in `tests/test_ocr_check.py`); phases 2-5 are design only. No benchmark numbers have been measured yet.** Born from the survey of Unstructured (`docs/design/2026-12-document-ideas-unstructured.md`, point 2).
ERI's fear about OCR is not a wrong letter but **plausible text that was never on the page** in a legal or financial document (the
generative `paddleocr-vl` backend) and, with the CPU engine, **a digit that changed**. Today the only signal is the engine's own
`ocr_confidence`/`ocr_min_confidence` (mean and lowest page, `payload.ocr_metadata`), which says how sure the engine is, not whether it is right,
and nothing reads it. This section specifies (1) an objective, reproducible benchmark of the OCR against pages with known text, (2) a guard
at ingest that flags doubtful figures, (3) what the system does with a flagged document. Everything is off by default.

### 928.1 Contract

**Reference set** (`scripts/eval/ocr_check/`, phase 1).
- Pages are **generated**: invented Italian documents (contracts, utility bills, lab/medical reports, letters, tabular sheets, price lists),
  rendered to PNG/PDF at 150 dpi (the ingest rendering) from templates with a seed. The generator writes, per page, `ref.txt` (reading
  order), `cells.json` (for tables: `[[row, col, text]]`), `numbers.json` (every figure the page contains with its kind: amount, date,
  percentage, IBAN, codice fiscale, VAT number, quantity) and the degradation applied.
- Degradations, each at three levels and recorded: Gaussian blur, noise, skew up to 3 degrees, JPEG quality, low contrast, a phone-photo
  simulation (perspective + shadow), small font, two columns, a stamp over text. A `clean` level is always present.
- A small **public** set: Italian statute text (public domain) rendered by the generator, for real vocabulary and article structure.
- **Never** a real document of any user, never a page from a real corpus, never real names or numbers: the generator draws names, companies,
  addresses and amounts from invented lists (the same privacy rule as `docs/dev/eval.md`). The privacy guard covers the folder.

**Run.** `python3 scripts/eval/ocr_check/run.py --backend paddle|vlm --engine-url ... --set clean,blur2,...` calls `ocr-proxy`'s `POST /ocr`
(header `X-Filename` mandatory for images, see the host notes) with the page and records text, `ocr_engine`, `ocr_confidence`,
`ocr_min_confidence`, time. Deterministic given the seed. `--fake oracle|noisy` runs the metrics without any engine (CI).

**Metrics** (`scripts/eval/ocr_check/metrics.py`, standard library only; each defined on text after NFKC, case kept, whitespace collapsed,
line-end hyphenation joined):

| Name | Definition |
|---|---|
| `cer`, `wer` | Levenshtein distance over characters / words divided by the reference length |
| `added_char_rate` | characters in *insertion* operations of the character alignment, divided by reference length |
| `missing_char_rate` | characters in *deletion* operations, same denominator |
| `added_token_rate` | OCR word/number tokens with no counterpart in the multiset of reference tokens, divided by OCR tokens |
| `num_recall` | reference figures found exactly in the OCR text |
| `num_altered` | OCR figures absent from the reference but at edit distance 1-2 from a reference figure of the same kind (a swap, a dropped or doubled digit, a misread separator), per reference figure |
| `num_invented` | OCR figures with no reference figure within distance 2 |
| `cell_f1` | F1 of normalised table cells; matched by (row, column) when the engine returns geometry, otherwise as an unordered bag, and the report says which |
| `row_integrity` | share of reference rows whose cells all land in one OCR line/row |
| `empty_rate` | pages with no OCR text whose reference has text |

Figures are compared **after** locale normalisation (`1.234,56`, `1234.56`, `€ 1.234,56` are one amount) so that a format change is not
counted as an alteration, and an amount that changes value is.

**Report.** Per backend x family x degradation: every metric with a paired bootstrap CI over pages; a comparison mode `paddle` vs `vlm`
(page-paired); a one-page Markdown summary in `docs/benchmarks/ocr-no-invention.md`. Aggregates only.

**Thresholds.** Not fixed before phase 1. Starting hypothesis, to be replaced by measured values: per family, alarm when
`added_token_rate` is above twice the paddle baseline of that family, or `num_altered + num_invented` above 0.5% of reference figures on
`clean` pages; a backend may be used for a legal or financial family only if it is not worse than paddle on `num_altered + num_invented`.

**Ingest guard** (phase 2, `mem0-ingest`, `OCR_GUARD=off|shadow|mark|mask`, default `off`). Computed for every OCR'd document, from the
text and `ocr_metadata` only:
1. `confidence`: `ocr_min_confidence` below `OCR_GUARD_MIN_CONF` (default set from phase 1) flags the page; per-line/per-number
   confidences, if `ocr-proxy` returns them (a host change, to confirm), flag the number.
2. `figures`: pure checks. Dates parse and fall in a plausible range; IBAN mod-97; codice fiscale check character; VAT number check digit;
   amounts match the Italian format; when a document lists line items, **sum of items = total**, and VAT at 4/5/10/22% is consistent with the net; a figure
   repeated on a page (summary and table) agrees with itself. A failed check names the figure and the page.
3. `consensus` (phase 4, `mask` only): the flagged pages are re-read by the other backend (`OCR_BACKEND` flipped for that call) and the
   figures compared; a figure that differs is `doubtful`.

The result is `ocr_metadata.review = {"level": "ok|suspect", "reasons": [{"check", "page", "figure"?}], "guard": "v1"}`. It is a **signal**,
never a correction: the guard does not edit text and does not call a model.

**Actions on `suspect`.**
- `shadow`: write `review`, count in the Prometheus/health counters (`ocr_guard_total{level,reason}`); no other behaviour.
- `mark`: `review` is returned with search hits and `get_document`; brain-assist adds one sentence to an answer that rests on a flagged
  document; the dashboard lists them with the reasons; the file stays indexed as today.
- `mask`: in the **indexed** text of a flagged document (embedding and FTS, not the stored original and not the file) each doubtful figure
  is replaced by `[?]`; `content_hash` and the stored text are unchanged; re-ingesting with the flag off restores it. Only figures, never
  words.

**Not done, on purpose:** automatic correction of a number; dropping or hiding a document; asking a model to «repair» the OCR; any real
document in the reference set; changing `OCR_BACKEND`'s default (the benchmark informs it, a person decides).

### 928.2 Tests and what is verified

- Unit tests of the metrics with hand-built pairs (an inserted line is `added_char_rate` and not `cer` alone; `1.234,56` vs `1.284,56` is
  `num_altered`; `1.234,56` vs `1234,56` is not; a dropped column changes `row_integrity`); a fake backend `oracle` must score 0 error and `noisy`
  a known amount.
- Tests of each figure check against valid and invalid IBAN/CF/VAT built from invented values, and of the sum/VAT check.
- `tests/` guard that `scripts/eval/ocr_check/` contains no file other than generated or invented data (privacy-guard already runs).
- Phase 1 acceptance: the benchmark runs end to end on CPU in under an hour for 200 pages, twice with the same seed gives identical
  numbers, and the report states the paddle and VLM numbers per family. Phase 2 acceptance: in `shadow` over two weeks of real ingest, the
  flag rate per source is known and a manual look at 30 flagged and 30 unflagged documents (by the owner, in place, no copies) gives the
  precision of each check; `mark` only if flagged precision is high enough that the owner agrees the caveat is worth its noise.

### 928.3 Phases

1. Generator + metrics + CLI + `--fake` modes + tests (CI), no engine needed. 2. Benchmark run paddle (CPU, ~40 min for 200 pages at
300/hour) and VLM (40 pages, ~80 min GPU at 30/hour, at night); note `docs/benchmarks/ocr-no-invention.md`. 3. `figures` + `confidence`
checks, `shadow`. 4. `mark`. 5. `consensus` + `mask`, only if the shadow rate and precision justify it.
