# Document ideas from Unstructured: structure-aware chunks and an OCR no-invention check

Status: investigation and design, 2026-12-14. **Nothing here changes behaviour.** The one new SPEC section is
[§928](../brain-assist/spec/0928-ocr-no-invention-check.md) (point 2). Code facts were read on `origin/main`
(7f58a6257) on the same day. Design inspired by the project below; **no code was copied or read beyond its README and
two documentation pages**, and the library is **not adopted**.

## Riepilogo in italiano

- **Fonte.** Unstructured (Apache-2.0, libreria Python per preparare documenti agli LLM). Letti: README e la pagina sul chunking.
  La pagina delle metriche (`docs/metrics.md`) non esiste piu' a quell'indirizzo (404): le definizioni esatte di «tokens added» e
  delle metriche sulle tabelle **non le ho lette**, le ricostruisco dal nome e lo dico dove conta. I numeri del loro benchmark sono
  **dichiarati dal produttore** (e confrontano due set diversi: 1.000+ pagine contro 224), non riprodotti.
- **1. Chunk che rispettano la struttura: FARE DOPO.** Prima si misura. Oggi `chunk_spans` taglia a 800 caratteri (sovrapposizione 100,
  `eri-rag-api/server.py:424-470`), senza sapere cosa sia un titolo o una tabella. Ma il guadagno e' limitato da due fatti: Paperless
  entra come testo piatto (il suo `content`, SPEC §156) e PaddleOCR-CPU restituisce testo senza layout, quindi la struttura esiste
  davvero solo per Markdown (SiYuan, AFFiNE), docx/xlsx e i PDF con testo. E il tetto del recall «parafrasi» (.44) non e' fatto
  di chunk: `docs/benchmarks/rag-fts-relaxed.md` mostra che allargare il pool non cambia nulla. Si parte da un **A/B su indice di prova**
  con documenti italiani sintetici (fase 0, solo misura), e si procede solo se il guadagno ha l'intervallo di confidenza che esclude 0.
- **2. Metrica anti-invenzione per l'OCR: FARE.** E' l'unica idea che aggiunge qualcosa che oggi manca del tutto: il solo segnale
  sull'OCR e' `ocr_confidence`/`ocr_min_confidence`, che dice quanto il motore e' *sicuro*, non quanto ha *ragione*. Fase 1: set di
  pagine **sintetiche** con testo di riferimento noto per costruzione + CER/WER, celle di tabella, caratteri aggiunti, **numeri
  alterati**. Fase 2: guardia in ingest (coerenza delle cifre, accordo fra due motori solo sui documenti dubbi), prima in `shadow`.
  SPEC §928.
- **Ordine:** (a) §928 fase 1 (benchmark OCR, offline, CPU) ; (b) chunking fase 0 (set sintetico + indice di prova), che riusa lo
  stesso generatore di pagine; (c) §928 fase 2 in shadow; (d) chunking fasi 1-3 solo se (b) vince; (e) §928 fase 3 (azione sul documento).

## 0. What Unstructured is (README + chunking page only)

| Piece | What it says |
|---|---|
| Partitioning | `partition()` detects the file type and routes it to a per-format partitioner; output is a list of **typed elements** (title, narrative text, list item, table, image, ...) with metadata (page number, coordinates, parent). Extras per format (`unstructured[docx]`). |
| System dependencies | `libmagic`, `poppler-utils` (PDF/images), `tesseract-ocr` (+ language packs), `libreoffice` (Office). Pandoc is bundled. |
| Chunking | Works on elements, not on raw text. `basic`: pack consecutive elements up to `max_characters` (default 500), soft limit `new_after_n_chars`; an oversized element is split alone. `by_title`: also **starts a new chunk at every Title**, so a chunk never spans two sections; `combine_text_under_n_chars` merges tiny sections caused by false titles; `multipage_sections` lets a section cross a page. |
| Tables | A table is **always isolated** (never merged with text); if it exceeds the limit it is split into `TableChunk`s. |
| Overlap | Only when splitting an oversized element; `overlap_all` for every chunk is documented as possibly «polluting». |
| Metadata | A chunk keeps `orig_elements` (the elements it was made of, with page and coordinates, compressed), so page info is a *set* when a chunk spans pages. |
| OSS vs hosted | The library is free «and stays free»; the better quality is the paid **Transform** API. Batch ingestion is a separate project (`unstructured-ingest`). |
| Telemetry | On by default (one ping on import, one per top-level partition call, no content); opt out with `DO_NOT_TRACK`/`SCARF_NO_ANALYTICS`. |
| Vendor benchmark | Table cell content 0.866 (Transform) vs 0.426 (OSS); cell spatial 0.853 vs 0.498; adjusted CCT (text accuracy) 0.878 vs 0.715; **tokens added** 0.050 vs 0.119 (lower is better). Published by the vendor, different page sets (224 vs 1000+ pages): **not independent, not comparable to ERI**. |

Two things worth taking from it, as *ideas*: (1) chunk on the document's structure instead of a character counter, keep tables whole;
(2) measure the OCR/parser on **tables** and on **what it adds**, not only on character error rate. The number that says the free
version gets 43% of table cell content right is also a reminder: tables are where extraction fails, and nobody on the market has solved
them.

## 1. Structure-aware chunking

### 1.1 What ERI does today

| Piece | Where | Fact |
|---|---|---|
| Chunker | `eri-rag-api/server.py:424-470` (`chunk_text`, `chunk_spans`) | Window of 800 chars, cut at the last `\n\n`, else last sentence end or `\n`, only if past half the window; overlap 100; chunks under 40 chars dropped. Knows nothing about titles, lists or tables. |
| Spans | same, `chunk_spans` | Returns `(chunk, start, end)`; used by §156 to give each chunk `page_start`/`page_end` (`chunk_pages`, `server.py:717`). Any new chunker **must keep returning spans**, or PDF citations at the page break. |
| Embedding | `server.py` N9 | `RAG_CONTEXTUAL_EMBED=1` prepends one line (title, source, date) to the embedded text; stored text, FTS and citations stay raw. Off by default. A section path is a natural second line of the same header. |
| Search | `server.py:1282-1310` | Hybrid: pgvector + Postgres FTS, RRF (k=60), cross-encoder rerank of the top `RERANK_TOPN` (12) through `sb-reranker` (bge-reranker-v2-m3, CPU). |
| Payload | `server.py:1334` | `chunk_index`, `part_index`/`part_total`, `page_start`/`page_end`, `page`. No section, no element type. |
| Sources | `mem0-ingest/ingest_core/` | Paperless: its own `content`, flat text (SPEC §156). Nextcloud: `extract_docs.py` (docx paragraphs and tables joined with tabs, xlsx, PDF text layer or OCR, `PDF_PAGES`). SiYuan, AFFiNE, HiNotes: Markdown-ish text. Immich, Calendar, Monica: short generated records (one or few chunks, structure irrelevant). |
| OCR text | `extract_docs.py:42-77, 274-295` | `ocr-proxy` returns text + `ocr_engine` + `ocr_confidence` (+ `ocr_min_confidence`); stored as `payload.ocr_metadata`. PaddleOCR-CPU returns lines, **no layout, no table structure**. |
| Evaluation | `scripts/eval/rag_modes.py`, `docs/benchmarks/rag-fts-relaxed.md`, `docs/dev/eval.md` (SPEC §162/§742/§790) | `rag_modes.py` runs FTS/vector/hybrid/rerank on real chunks, read-only, with paired bootstrap, and can import a **patched server module** (`--server`, `--set K=V`). `assist.eval` (§162) scores whole turns; `eval-ab.md` compares models and prompts, not retrieval. |
| Already structured, elsewhere | the separate rag-fiscale project (out of scope) | Chunks per article / normative unit, i.e. exactly what by_title does for legal text, by construction of the source. A proof that structure-first chunking is the natural fit when the source gives it. |

### 1.2 What it would add, honestly

What structure can buy: (a) a clause or a table row no longer cut in the middle; (b) a table answered from one chunk with its header;
(c) a **section path** («Art. 7 > Penali») usable in the citation and as extra context for the embedder and the reranker; (d) fewer
useless chunks (an 800-char window of a bill's footer).

What limits it here, in order of weight:

1. **Where structure exists.** Real titles/tables reach the chunker only from Markdown (SiYuan, AFFiNE), docx, xlsx and PDFs with a text
   layer *if* we read their layout (today we read plain text). The OCR path (scans, phone photos, the legal letters that matter) arrives
   as lines. Paperless arrives as flat `content`. For those, structure must be **guessed** (numbered headings `Art. 3`, `1.2`, ALL-CAPS
   lines, lines ending without a period followed by a blank line), with a false-title risk that Unstructured itself documents
   (`combine_text_under_n_chars` exists because of it).
2. **The measured ceiling is not chunking.** On the real corpus, recall@10 of paraphrase queries is .44 and widening the candidate pool
   to 100/50 changes nothing (`rag-fts-relaxed.md`): the target chunk is not in the vector top 100 and not lexically reachable. A chunk
   that *carries its section title* attacks exactly that (a chunk from «the fourth paragraph of a contract» does not say which
   contract: the N9 argument), so the plausible gain is on paraphrase queries over long, headed documents. For exact-term queries
   (MRR .72-.76) there is little room.
3. **Bigger chunks cost.** by_title chunks are variable and often larger than 800. The reranker truncates documents; a long table chunk
   embedded as one vector is blurrier than five row chunks. Whole tables help «what is the total» and hurt «which row mentions X».

My estimate, to be replaced by the experiment: **no change on exact-term queries; +0.02 to +0.06 recall@10 on paraphrase queries over
headed documents (contracts, regulations, manuals), about 0 on bills, letters and notes; clearly better on questions answered by one
table**, with a corpus-wide effect small enough to be inside the noise unless the set is stratified. That is a guess; the plan below
exists to avoid believing it.

### 1.3 Design

**Elements.** A pure function `to_elements(text, hints) -> [Element(kind, text, level, page, span)]`, `kind ∈ title | paragraph |
list | table | other`. Three feeders, from strongest to weakest evidence of structure:
Markdown (`#` levels, pipe tables, list markers), docx/xlsx (the extractor already walks paragraphs and rows; keep the style name
`Heading n` and the row boundaries instead of flattening), and plain/OCR text (heuristics above, conservative: when unsure, `paragraph`).
Nothing is invented: elements partition the original text; `span` is the offset into it.

**Chunks.** `chunk_structured(elements)`:

- start a new chunk at a `title` (never merge across two sections); put the title **and its parents** in `section_path`, but keep the
  stored text as the original characters (as N9 does: the path is a header for embedding and rerank, not part of `text`);
- pack paragraphs and lists up to a **soft** 800 and a **hard** 1200 characters (today's size is the soft target, so the cost stays
  comparable); merge a section under ~150 chars into the next (false titles);
- a `table` is its own chunk(s): whole up to the hard limit; beyond it, split by **row groups with the header row repeated** in each
  (Unstructured splits blindly with `TableChunk`; repeating the header is the part we want, because «2024 | 1.200,00» without a column
  name is not retrievable);
- overlap 100 only where a paragraph had to be cut in the middle (Unstructured's default logic), not between sections (today it is
  always 100; clean boundaries do not need it, and the duplicates inflate the index);
- every chunk returns `(text, start, end)` over the original text, so `chunk_pages` and §156 work unchanged.

**Payload (additive, old rows unaffected).** `section_path` (list of strings, each ≤120 chars), `element_kinds` (e.g. `["table"]`),
`chunker: "v2"`. No change to `content_hash` or the text.

**Citations.** The cite object already carries source, doc id, `chunk_index` and `page`. Add `section` (the last two path levels) so the
answer says «contract, Art. 7 Penali, p. 3» and `get_document` can open at the section. Nothing in the API removes a field.

**Rerank.** The cross-encoder is given `section_path + "\n" + text` for scoring (like the embedder in N9), the stored text is
untouched. Measured separately (variant D below): it is the cheapest piece and the one most likely to help paraphrase.

**Flag and rollout.** `RAG_CHUNKER=flat|structured`, default `flat` (= today, byte for byte). Applies to documents ingested **after**
the flip; old chunks stay in the same vector space (they are only different cuts), so the corpus can be mixed, as N9 already allows.
A per-source switch (`RAG_CHUNKER_SOURCES=siyuan,affine,nextcloud`) so that Paperless/OCR text, where structure is guessed, can stay flat.
Rollback: flag to `flat`; the rows with `chunker=v2` can be deleted and re-ingested by content hash (needs the existing force-reindex
path; to be checked in phase 2, not assumed).

### 1.4 The experiment (phase 0: measurement only)

**Corpus (synthetic, no real document).** ~150 Italian documents generated from templates with invented data, in five families:
contracts (numbered articles, penalties, deadlines), utility bills (summary box + consumption table + footer), medical reports
(sections: anamnesi, esame, conclusioni; a lab-values table), letters (little structure), and table-heavy sheets (tariffs by year,
instalment plans, price lists; some spanning pages). Because the generator knows every fact, each document yields **gold questions with
the exact fact string**: ~6 exact-term questions («qual e' il canone del terzo anno»), ~6 paraphrase questions (no word of the
fact's label reused), 2 table-cell questions. About 2.000 questions. Every document is also rendered to **PDF + degraded PNG** (the
same generator as §928, which therefore pays for both) so the OCR text path is exercised as well as the clean path. A second small run
uses the real corpus in-container with aggregates only, exactly as `rag_modes.py` already does (its sample files stay off GitHub).

**Index de prova (no reprocessing of the corpus).** A scratch table `eri_rag_exp` with the same schema as `eri_rag`, created and dropped
by the harness, holding **only the synthetic documents**, once chunked flat and once structured (the `chunker` payload key tells
them apart; or two tables for a cleaner join). Embeddings from the same bge-m3 through the embedding alias (a few thousand
chunks: minutes). Search runs the production SQL/RRF/rerank through the `rag_modes.py run --server <patched module>` mechanism, pointed
at the scratch table. The real corpus (494k chunks) is not touched.

**Variants.** A: flat 800/100 (today). B: structured, titles only. C: B + tables whole with repeated header. D: C + section path in the
embedded text and the rerank input. E: D without overlap. Each variant also against the OCR text of the same documents.

**Metrics.** Document-level recall@1/5/10 and MRR (chunking-neutral: the target is the document); **fact-hit@k**: whether the gold
fact string appears in the concatenated top-k chunks (this is what the answering model actually receives, and it is fair across
chunkers; chunk-id hit is not, because chunk ids differ); table-question fact-hit; tokens in the top-5 context (cost of bigger chunks);
index size; p50/p95 latency. Paired bootstrap CIs, per family and per query style, as `rag_modes.py compare` already prints.

**Acceptance bar** (same shape as `rag-fts-relaxed.md`, so results are comparable): paraphrase fact-hit@5 up by at least 0.05 with the CI
excluding 0, exact-term not worse than -0.01, table questions up, p95 under 400 ms, top-5 context under +30%. Otherwise it ships **off**
and the finding is written up as a benchmark note, as was done for relaxed FTS.

**Cost.** Generation and OCR of 150 documents: CPU, about 2.000 pages-equivalent is not needed, ~400 pages at 300 pages/hour is about
80 minutes; embedding a few thousand chunks, minutes; reranking, CPU (~250 ms per query, 2.000 queries x 5 variants is about 40
minutes). The GPU is needed only for question paraphrasing if done by a model (once, cached).

### 1.5 PRs (small, each reversible)

| # | PR | Content | Risk |
|---|---|---|---|
| 0a | generator + gold questions | `scripts/eval/synth_docs/` builds the documents, PDFs, PNGs and gold JSON (shared with §928) | none (offline) |
| 0b | A/B harness | extension of `rag_modes.py` for a scratch table + fact-hit metric + report | none |
| 0c | benchmark note | `docs/benchmarks/chunking-structured.md` with numbers, whatever they are | none |
| 1 | `to_elements` | pure function + tests, unused | none |
| 2 | `chunk_structured` | behind `RAG_CHUNKER`, spans preserved, payload keys, tests that `flat` is byte-identical to today | low |
| 3 | citations + rerank header | `section` in the cite, rerank input prefixed | low |
| 4 | per-source enable | only the sources that won; docs updated | medium (mixed corpus) |
| 5 | optional re-chunk of selected documents | by content hash, never the whole corpus | medium |

Phases 1-5 start **only** if 0c meets the bar.

### 1.6 Risks

False titles from the heuristics (mitigation: conservative classifier, merge of small sections, per-source switch); bigger chunks
degrading the reranker (measured by variant D and the context-tokens metric); a mixed corpus ranking old and new chunks unevenly
(measured, and N9 already lives with it); page citations breaking (the spans contract and the byte-identical `flat` test);
the harness measuring a synthetic world that is cleaner than real documents (hence the second, real-corpus aggregate-only run).

### 1.7 Verdict: FARE DOPO

Phase 0 is cheap and worth doing now because it also pays for §928; everything that touches the ingest path waits for its numbers.

## 2. OCR no-invention check

### 2.1 What ERI does today

- **Topology** (host documentation): Open WebUI, brain-assist, mem0-ingest -> `ocr-proxy:8091` (splits PDFs at `MAX_PAGES` 10, sniffs the MIME,
  limits concurrency, chooses the engine through `OCR_BACKEND`) -> `paddle-ocr:8092` (PP-OCRv6 medium on OpenVINO, CPU, ~300 pages/hour)
  or, with `OCR_BACKEND: vlm`, `paddleocr-vl` on the GPU (generative, ~30 pages/hour, better on tables and layout). Only the clients are in
  this repo: `ocr-proxy` and `paddle-ocr` are host services.
- **What the client keeps.** `mem0-ingest/ingest_core/extract_docs.py:74-77, 292` stores `ocr_engine`, `ocr_confidence` (mean over pages),
  `ocr_min_confidence` (lowest page), `ocr_pages` in `payload.ocr_metadata` (`rag.py:113-132`). Nothing reads them to decide anything.
- **Why it matters.** PaddleOCR-CPU *reads* detected boxes, so its mistakes are mostly confusions (0/O, 1/l, 5/S, dropped digits, merged
  columns). The VLM *rewrites* the page token by token: its failure is **fluent text that was never on the page**, and on a legal
  document that is the worst case, because plausible wrong text goes straight into the embeddings and, through `ask_brain`, into an
  answer with a citation. The same host notes record Unlimited-OCR Q4 at CER 15.64% vs 0.74% (third-party figures) and the
  `{"text":""}` silent-failure trap in the `paddle` branch: both are cases where **no signal existed** until someone read the text.
- **The only existing benchmark** is `docs/benchmarks/ocr-max-side.md` with `docs/benchmarks/tools/ocr_max_side_synth.py`: synthetic pages with
  known text, which already compared OCR output against ground truth. It measures one knob; it is the seed for what follows.

### 2.2 What Unstructured's metrics suggest

Two ideas, not their numbers: (1) measure **tables at cell level**, content and (for engines that give geometry) position; (2) measure the
**invented** part separately from the **missing** part: an engine that drops a line and one that adds a line have the same edit distance
and opposite risks. Their definitions of «tokens added» I could not read (see the Italian summary); the metric below is defined from
scratch and is what ERI needs: tokens (and digits) in the OCR text that **do not occur in the reference**.

### 2.3 The check (full contract in SPEC §928)

**Reference set.** Synthetic pages only, generated by the same generator as §1.4: invented Italian contracts, bills, lab reports, letters,
tables, rendered at 150 dpi (the ingest rendering) with controlled degradation (blur, noise, skew, JPEG, low contrast, a phone-photo
simulation, small fonts, two-column layout, stamp over text). The reference text and a **cell grid** for each table are known by
construction. A small public-domain set (Italian statute text from Normattiva/Gazzetta, rendered by us) adds real vocabulary and article
structure. Never a real user document, never a scan from the owner's corpus.

**Metrics** (per page and per family, with the engine and backend as dimensions):

| Metric | Definition | Why |
|---|---|---|
| CER / WER | normalised edit distance, after Unicode NFKC, whitespace and hyphenation-at-line-end normalisation | baseline, comparable to the ocr-max-side benchmark |
| **Added-characters rate** | characters of the OCR text that fall in *insertion* operations of the alignment, per reference character | the invention measure; separate from deletions |
| **Added-token rate** | share of OCR tokens (word, number) with no counterpart in the reference token multiset | closest to «tokens added» |
| **Number fidelity** | numbers, amounts (`1.234,56 EUR`), dates, percentages, IBAN, codice fiscale and VAT numbers, extracted by regex from both sides: *recall* (reference numbers found), *altered* (OCR number absent from the reference but within edit distance <= 2 of a reference number: a digit swap or drop), *invented* (no near neighbour) | the metric that matters for a legal and financial RAG |
| Table-cell F1 | cells compared as strings (normalised) matched by row/column when the engine gives geometry, otherwise as an unordered bag; **row integrity**: cells of one row stay in one line | tables are where extraction fails |
| Empty-page / drop rate | pages returned with no text while the reference has some | the silent-failure trap |

**Thresholds** are the one thing not to invent here: phase 1 *measures* and writes the table; alarm levels are then set from the
distribution (proposal: alarm if the added-token rate of a family exceeds 2x the paddle-CPU baseline of that family, **and** an absolute
cap of 0.5% altered/invented numbers on clean pages; the VLM backend must beat or match paddle on numbers to be allowed for legal
documents). The proposal is a starting hypothesis, not a result.

**Run and cost.** Entirely offline, no real data. 200 pages x paddle-CPU at 300/hour is about 40 minutes of CPU; the same pages through
the VLM at 30/hour is about 7 GPU-hours, so the VLM arm runs at night on a small subset (40 pages, ~80 minutes) and is repeated only when
the model changes. Deterministic given the seed; a CI-light mode with 10 pages checks the harness itself with no model.

### 2.4 The ingest guard

At ingest there is no reference, so the guard uses **signals that correlate with error**, cheapest first:

1. **Confidence.** `ocr_min_confidence` and `ocr_confidence` already exist. Per-line confidences (not kept today; `ocr-proxy` would have
   to return them, a host change: a dependency to confirm, not assumed) give per-number confidence, the most useful form.
2. **Coherence of figures** (pure, local, no model): dates parse and are plausible; IBAN passes mod-97; codice fiscale passes its check
   character; amounts follow the Italian format and, when a document has line items, **the sum of items equals the total** and the VAT
   at 22%/10%/4% matches the net; a number repeated twice on a page (net in the table, in the summary box) must agree. A failure is a
   strong signal that a digit changed; a success is not proof (documented limit).
3. **Two-engine agreement, only on suspects.** A document flagged by 1 or 2 has its suspect pages re-read by the *other* backend, and
   the numbers are compared. Agreement raises trust; a disagreement on a digit is exactly the doubt we want to expose. It spends GPU only
   on the few flagged pages.

**What happens when it fires** (SPEC §928.4, in this order of boldness, each behind its own flag):

- `shadow`: compute, log counters and store `ocr_metadata.review = {level, reasons}`; change nothing. This is the first thing shipped, to learn
  the real flag rate before acting.
- `mark`: the document is marked `ocr_review: suspect`; search results and `get_document` carry it; brain-assist adds one line to an
  answer that rests on that document («the figures come from an OCR the system could not confirm») and the dashboard lists the documents.
- `mask`: in a suspect document only the **doubtful numeric tokens** are replaced by `[?]` in the *indexed* text (embedding and FTS), the
  stored original and the file stay intact, so a number that may be wrong cannot be retrieved as if it were right. Reversible: re-ingest
  with the flag off.

Never: auto-correct a number, silently drop a document, or call another model to «fix» the text (that is the invention we are measuring).

**Integration with `OCR_BACKEND`.** The benchmark decides *which backend is allowed for which family*: if the VLM beats paddle on tables but
adds characters on dense pages, the answer is a rule «vlm for tables, paddle for text», or vlm only with the guard in `mark` mode, and not
a global switch. The guard stays backend-agnostic: it reads the text and the metadata, whoever produced them.

### 2.5 PRs

| # | PR | Content |
|---|---|---|
| 1 | synthetic generator + reference format | shared with §1.5 0a |
| 2 | metric library + CLI + tests | pure Python, standard library, in `scripts/eval/ocr_check/` |
| 3 | benchmark run + note | `docs/benchmarks/ocr-no-invention.md`: paddle CPU vs VLM, per family |
| 4 | figure-coherence checks | pure functions with tests; `shadow` in `mem0-ingest` |
| 5 | shadow counters in the dashboard | flag rate by source |
| 6 | `mark` | flags in the payload, answer caveat |
| 7 | `mask` and two-engine consensus | only if 5 shows a flag rate that makes it worth it |

### 2.6 Risks

Synthetic pages are cleaner than a bad phone photo (mitigated by explicit degradation and by reporting per degradation level, and by the
statement that the thresholds are relative to the paddle baseline); false positives on the coherence checks (a bill whose total includes a
fee not itemised): this is why the first step is `shadow` and why `mask` touches only tokens, never a document; masking hides a right number
(cost: a missed retrieval, never a wrong answer: the right trade for legal text); per-line confidences need an `ocr-proxy` change.

### 2.7 Verdict: FARE

## 3. What of Unstructured we do NOT need

| Item | Why not |
|---|---|
| The library itself | Heavy native dependencies (`tesseract`, `poppler`, `libreoffice`, `libmagic`), several hundred MB per image, a second OCR stack next to PaddleOCR that we measured and tuned. Adopting it would also make the images depend on system packages they do not need today. |
| Tesseract as OCR | We use PaddleOCR via `ocr-proxy`; its quality on our pages is the thing to measure (§928), not to replace by a worse engine without a measurement. |
| The paid Transform API | Better quality is the vendor's own claim, on their own benchmark; it sends the documents to a third party, which is exactly what a self-hosted personal brain does not do (and legal letters are the worst thing to send). Not for the default product; if ever, an opt-in BYOK engine behind the same `ocr-proxy` contract, evaluated by §928 first. |
| Telemetry | Analytics pings by default (opt-out). Out of the question as a dependency; one more reason not to import it. |
| `unstructured-ingest` and its connectors | ERI has its own connectors (`packages/brain_core/connectors/`, `mem0-ingest/`) with per-user scopes, privacy guard and deletion semantics. |
| Their element taxonomy as a schema | Eight-plus element types and coordinates in every record is more than a chunker needs; we keep five kinds and a span. |
| `by_page`/`by_similarity` strategies | Not read; and page boundaries are handled by §156 metadata, not by splitting. |
| `overlap_all` | Their own docs warn it pollutes clean chunks. |

## 4. What is already ours

| Unstructured does | ERI already has |
|---|---|
| Detects the file type and routes to a partitioner | `ocr-proxy` sniffs the MIME and routes; `mem0-ingest` `extract_docs.py` picks an extractor per format (PDF text layer, docx, xlsx, HTML, e-mail, ebooks, images through OCR, archives) |
| Splits long PDFs | `ocr-proxy` splits at `MAX_PAGES` 10; ingest renders at 150 dpi, optional `OCR_MAX_SIDE` (benchmarked, shipped off) |
| Concurrency and throttling | `ocr-proxy` limits concurrency; `mem0-ingest` runs `nice`/idle-class backfills |
| Page number in metadata | `page_start`/`page_end` per chunk, citations that open the PDF at the page (§156), backfill without re-embedding |
| Contextual header for retrieval | N9 `RAG_CONTEXTUAL_EMBED` |
| Hybrid search and rerank | RRF + `sb-reranker`, retrieval benchmarks with bootstrap CIs (`rag_modes.py`) |
| Per-engine confidence | `ocr_confidence`, `ocr_min_confidence`, `ocr_engine` in `ocr_metadata` |
| A benchmark of OCR against ground truth | `ocr_max_side_synth.py` (one knob): the seed of §928 |
| Chunks of legal text by unit | rag-fiscale (separate project): per article |

## 5. Priority and phases

1. **§928 phase 1 (FARE, now):** generator + metric library + the paddle-vs-VLM benchmark. Offline, CPU, no risk, and it answers a question
   the host notes have carried since 2026-08-31 with only third-party numbers.
2. **Chunking phase 0 (now, same generator):** gold questions, scratch index, A/B report. Costs little extra over 1 and decides whether
   anything else is worth building.
3. **§928 phase 2 (`shadow`)** in ingest: figure-coherence counters. Needs no model and no host change.
4. **Chunking phases 1-3**, only if phase 0 meets the bar; per-source.
5. **§928 phase 3** (`mark`, then `mask`/consensus) once the shadow flag rate is known.

## 6. Decisions for the owner

1. Approve a **synthetic-only** reference set (invented Italian documents + public-domain statute text), with no real document ever used
   for OCR evaluation? (Recommended; the cost is that very bad real scans are under-represented, which is why thresholds are relative.)
2. If the guard finds a doubtful figure, what is the default: `mark` only (the answer carries a caveat) or also `mask` (the doubtful number
   is not indexed)? Recommended: `mark` first, `mask` for legal and financial families only after the shadow data.
3. Accept that chunking ships **only per source and only if the A/B wins**, which may mean it never ships for Paperless/OCR text.
