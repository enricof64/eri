## 166. Reliable memory: provenance per fact, contradictions with documents, one-tap review (2026-11-06, branch `feat/memory-provenance`)

**Why.** On 2026-11-05 three wrong facts (a guarantee fee, a loan duration, a deposit) distilled from a chat where ERI itself was wrong were injected by prefetch, and the model trusted them over the contract they came from (5 of the 28 eval failures, §162.5). A memory is a sentence: on its own it does not say whether the person said it, a document holds it, or the assistant wrote it. This section makes that visible to the model and to the person. Which facts are distilled, and the prompt rule «a document wins», are §163 (branch `feat/rag-quality`); here: provenance, contradiction detection and the review UI.

### 166.1 Provenance (`mem0-api/mem0api/provenance.py`)

Every memory read through mem0-api (`GET /v1/memories/`, `GET /v1/memories/{id}`, `POST /v1/memories/search/`, the `memory` layer of `/v1/ask`) carries `provenance`:

| field | meaning |
|---|---|
| `kind` | `stated` (the person typed it or asked to save it) · `document` (quoted/distilled from a document) · `conversation` (from a chat) · `imported` (Hermes' memory files) · `derived` (consolidation, insights) · `scenario` (L2/L3 syntheses) · `unknown` |
| `doc_id`, `title`, `source`, `page`, `quote` | the document (for `document`); `page` when the writer knew it |
| `conversation_id`, `channel`, `said_by` | the chat (`said_by`: `person`, `assistant`, or absent = not known) |
| `confidence` | the distiller's, when there is one |
| `created_at`, `updated_at`, `confirmed_at`, `confirmations` | dates and how many times the person confirmed it |
| `conflicts` | open conflicts with documents (166.2), each `{doc_id, title, page, memory_value, document_value, snippet, method, detected_at}` |
| `status` | `conflict` · `confirmed` · `unconfirmed` |
| `needs_review` | a conflict, or a `conversation` fact not said by the person and not confirmed |
| `label` | a short English tag for the model, e.g. `remembered from a chat, unconfirmed` · `from document "Offerta.pdf" p.2` · `stated by the person` · `…; CONFLICTS with document "Contratto" p.4: it says euro 1.500,00` |
| `inferred` | `true` when rebuilt from older metadata, `false` when recorded |

Recorded: `metadata.provenance`, written by brain-assist's end-of-conversation memory (`kind: conversation`, the conversation id, `said_by` unknown), by the `remember` tool (`said_by: person` when every number in the fact is one the person typed in that turn, else `assistant`), by the app's «Ricorda» (`stated`), and by the review actions. Inferred for everything older, never invented: `distilled` + `source_doc_id` (or, for an early pass, only the title) → `document`; tags `fine-conversazione` / `assist-chat` / `hermes-chat` or an AI client's `source_ui` (Hermes, Claude Code…) → `conversation`; `hermes-sync` → `imported`; `consolidation`, `health-insights` → `derived`; `l2-scenario` / `l3-persona` → `scenario`; the dashboard/app manual entry → `stated`; otherwise `unknown`.

**Weight.** Retrieval multiplies a memory's score: confirmed ×1.12, stated ×1.05, a chat fact ×0.9 (×0.8 when the assistant said it), a conflicting one ×0.75 (in `/v1/memories/search/`'s `score_boosted` and in `/v1/ask`'s fusion).

**Prefetch.** The data, not the prompt: every memory line the model receives carries its label — the prefetch block (`- (ellis 2026-11-05; remembered from a chat, unconfirmed) …`) and `ask_brain`'s `[memory …] (from document "…" p.4) …`. The precedence rule's wording stays §163's.

**Measured on the real archive** (read-only, 2026-11-06, 4,217 live memories): `document` 3,871 (91.8%; 269 of them known by title only, 0 with a page — distillation never recorded pages), `scenario` 142, `conversation` 64, `derived` 56, `imported` 44, `unknown` 40 (0.9%). 64 enter «Da rivedere» today, all chat facts.

### 166.2 Contradictions with documents (`mem0api/conflicts.py`)

On access only — no nightly scan of all memories:

- **`/v1/ask`**: when a turn retrieves memories *and* documents, the top 8 memories are compared with the retrieved document chunks (`timings.conflicts`);
- **«Cosa so di te su X»** (`POST /v1/memories/about`, `check: true`): on demand, for a topic.

Deterministic first. Typed numbers — amounts (€, EUR, euro), percents, durations (months; years counted as 12 months; days), dates (numeric and «12 marzo 2026», IT/EN/FR months) — each with the content words around it (five before, two after the same clause; 5-letter stems, so «cauzione» meets «cauzionale»). A pair is about the same quantity when the words overlap; it is a **conflict** when the overlap is strong (a word right next to both numbers, or two shared words), the document has no equal value of that kind anywhere in the snippet, the memory holds only one value of that kind, the two amounts are within a factor 3 (a loan and its instalment are not the same quantity) and, for dates, the overlap is stronger. Number formats: «4.380», «5 269.00», «150.000,50», «60,000,000», «2,95».

Everything weaker is **ambiguous** and goes to the LLM lane: in-process queue (≤ 200), one call at a time after `MEMORY_CONFLICT_LLM_DELAY_S` (20 s) of quiet, batches of 8 pairs, at most `MEMORY_CONFLICT_LLM_DAILY` (30) pairs a day (0 = never), model `CONFLICT_MODEL` or the registry's `conflict_model`, else the general one. Verdict `conflict` / `agree` / `unrelated`. A pair is checked once per process (memory id + text + document chunk).

A conflict is stored on the memory (`conflicts`, at most 5, deduplicated); it closes when the memory no longer holds its value (an edit), when the person confirms the memory (its documents go to `conflicts_dismissed`), or with «usa il documento». `MEMORY_CONFLICT_CHECK=0` turns the check off.

**Measured** (read-only): each of the 3,600 distilled memories against its own evidence excerpt — which agrees by construction, so every flag would be a false alarm: 1,209 hold typed numbers, **0 conflicts**, 11 ambiguous (to the LLM). Before the factor-3/multiple-values/date rules and the mixed number formats it was 17 false conflicts. On the incident's deposit memory, which is still live, the documents a turn retrieves today flag it against the journal note that corrected it.

### 166.3 Review: web «Memorie» tab and Android «Memorie»

Same API for both (brain-assist proxies it for the app under `/v1/app`):

| action | mem0-api | app |
|---|---|---|
| «Da rivedere» | `GET /v1/memories/review?user_id=` (conflicts first) | `GET /v1/app/memory-review` |
| «Cosa so di te su X» | `POST /v1/memories/about {query, user_id, limit, check}` | `GET /v1/app/memory-about?q=` |
| Conferma | `POST /v1/memories/{id}/confirm` | `POST /v1/app/memories/{id}/confirm` |
| Correggi | `PATCH /v1/memories/{id} {memory, confirm: true}` → `stated`, confirmed | `PATCH /v1/app/memories/{id} {text, confirm: true}` |
| Elimina | `DELETE /v1/memories/{id}` (after a confirmation) | same as before |
| «Usa il documento» | `POST /v1/memories/{id}/use-document {doc_id?}`: the document's value replaces the memory's (first occurrence), provenance becomes that document, confirmed | `POST /v1/app/memories/{id}/use-document` |

`/v1/memories/review` is registered before `/v1/memories/{id}`. Every action checks write access on the memory's owner.

**Web** (`js/tabs/memorie.js`, pure rules in `js/tabs/memory-review-model.js`): the search box is «Cosa so di te su…»; every fact shows a source chip (a document opens its text through `/rag/document`, the page noted and the quote marked; a chat opens the conversation), the confidence, a badge in words (in conflitto / confermato / da confermare) and the conflict line («In conflitto con «X» p. N: la memoria dice …, il documento …»); actions Conferma, «Usa il documento», Correggi, Elimina. «Da rivedere» is a status strip above the list, like «Fatti in conflitto». **Android** (`MemoriesScreen.kt`, `MemoryProvenanceUi` in `core:model`): «Cosa so di te su…» search, a «Da rivedere · N» chip, source and badge on each row, and in the detail the source with «Apri il documento», the conflict, «Usa il documento», «Conferma», Correggi (the edit icon) and Elimina. A chat source is shown but not opened from the app.

**Tests.** `mem0-api/tests/test_memory_provenance.py` (inference per writer, recorded provenance wins, review state and weight, the incident's three numbers, magnitudes, English thousands, dates, ambiguous pairs; routes: provenance on get/list/search, weighting, review order and scope, confirm, use-document, patch with confirm, `/v1/ask` flags and stores a conflict, `/about`; the LLM lane's batch, verdicts and budget). `brain-assist/tests/test_memory_provenance.py` (labels in prefetch and `ask_brain` lines, `remember`'s speaker, the app routes forwarded in scope and refused out of it); `test_memory_end.py` checks the conversation provenance. `mem0-dashboard/tests/memory-review.test.mjs`. Android: `MemoryProvenanceTest` (core:model), `SectionsApiTest.memoryReviewActionsHitTheSameApiAsTheWeb` (core:network).


**Who may write the labels (added 2026-12).** The recorded `provenance` object and the review state (`confirmed_at`, `confirmations`, `conflicts`, `conflicts_dismissed`) are written only by first-party callers: the service credential (the token named in `BRAIN_SERVICE_TOKEN_NAMES`, default `internal-services`, or the value of `BRAIN_REST_TOKEN`) and the review routes. On `POST /v1/memories/` a write made with any other token has those keys removed, `source: manual` and the `brain-assist` tag dropped, and `source_ui` replaced by `api:<token name>`. The MCP server records `mcp:<token name>` from the verified token, whatever `source_ui` the client passes; such a row reads as a conversation, never as «stated by the person», until the person confirms or corrects it. Tests: `eri-brain-api/tests/test_memory_provenance.py`, `tests/test_mcp_owner_gate.py`.
