# Memories from documents: classify first, extract per fact, admit by rule, propose the rest

Status: design, 2026-11-29. Block B0 of the series (design + evaluation set + baseline). Nothing here changes the
distiller yet: the code arrives in B1 to B4, each behind its own PR. No real document, memory or id appears in this
file or in the evaluation corpus: every text used for measuring is invented.

## Riepilogo in italiano

- **Problema.** La distillazione trasforma documenti (Nextcloud, Paperless, ...) in memorie "fatti sull'utente". Il soggetto di
  un fatto e' sempre il proprietario della cartella: nessuno controlla di chi parla il documento, chi lo ha scritto, se le frasi
  sono affermazioni oppure opzioni di un quiz, esempi di una guida, dati finti di un mockup. Confidenza e `evidence` sono
  decorative, nessuna revisione, preferenze e relazioni non scadono, i riassunti L2/L3 copiano gli errori e perdono la fonte.
- **Rimedio in quattro mosse.** (1) Una chiamata SEPARATA classifica il documento prima dell'estrazione (con euristiche a costo
  zero davanti): solo i documenti "personali, su di lui" producono memorie, il resto resta nel RAG e non diventa mai ricordo.
  (2) L'estrazione e' per fatto, con `subject`, `speech_act` ed `evidence` VERIFICATA nel testo. (3) Regole di ammissione:
  ammesso / proposto / scartato; preferenze, salute, identita', relazioni e soggetti diversi dal proprietario non sono mai
  automatici: vanno in una tabella SEPARATA `memory_proposals` e diventano memoria solo con la conferma di una persona.
  (4) Filtro segreti, `nodistill` (distinto da `nobrain`), decadimento, riassunti rigenerati da zero.
- **Misura prima di toccare.** Un corpus sintetico di 49 documenti (it/en/fr), con controlli positivi, e un harness che usa un LLM
  VERO. Risultato base: con il prompt di oggi i quiz, le interviste, le schede persona e i modelli NON producono piu' fatti
  (il prompt v5 li gestisce gia'); le catture di interfaccia (mockup, screenshot demo) producono fatti falsi in modo
  sistematico; e il RICHIAMO sui documenti veri (buste paga, lettere, prestiti) e' basso, perche' il prompt restituisce `[]`
  troppo spesso. Quindi il criterio di successo di B1/B2 e' DOPPIO: zero fatti sbagliati sui negativi **e** nessuna perdita di
  richiamo sui positivi.
- **Decisioni che spettano al proprietario**: sezione 12.

---

## 1. Evidence (counts only)

An audit of the distilled memories of the main user found, in the memories distilled from documents: option lists of a magazine
quiz stored as preferences; ~80 facts taken from application mock-up screenshots (demo balances, a demo family, an allergy that
does not exist); contact sheets of OTHER people stored as facts about the owner; interviews and surveys of classmates; a
CV-writing guide's sample address stored as the owner's; secrets in clear (recovery codes, product keys, a PIN); the same person's
relative with three different names. About 2,100 distilled memories are live, **0 are confirmed**. The weekly summaries (L2/L3)
re-copied the false preferences into 11 summaries and exist in ~11 copies per category (the existing-summary lookup reads 3,000
rows of ~6,800). Two independent reviewers added: provenance did not mark documents as unconfirmed (fixed in `fd443e94b`), and
confidence (0.9 or 0.95 self-declared on 95% of rows) and `evidence` (never checked against the text) are decorative.

## 2. Principles

1. **A memory about a person needs a document ABOUT that person.** Not every document in a person's folder is about them.
2. **Classify before extracting, in a separate call.** The extractor is asked "what facts are in this?"; it is the wrong place to
   ask "should this document be mined at all?". A fused prompt gets both wrong in the same direction.
3. **Zero-cost evidence first.** Path, extension, source, structure and statistics decide the obvious cases without a model.
4. **Preferences, health, identity and relationships never become memories by themselves from a document.** They are
   proposals that a person confirms. Money, dates and obligations stated in a document ABOUT the owner may be admitted.
5. **Verify, do not trust.** The model's `evidence` must be found in the text; its numbers must appear in the text; its
   confidence is recorded and never gates anything.
6. **Separate table for proposals.** A `proposed` state on the memories table would oblige every reader (search, ask, prefetch,
   graph, summaries, exports, the apps) to filter it, and the first reader that forgets leaks it. A different table cannot leak.
7. **`confirmed_at` is a human act.** No backfill, no auto-confirmation, no "confirm all".
8. **Measure first, with a real model.** The evaluation set exists before the prompt changes; a mock proves plumbing, not quality.

## 3. Pipeline

```
connector -> RAG (always, unless tag nobrain)
          -> distill_candidates (unless nobrain OR nodistill OR path excluded)
claim -> [1 classify] --skip----------------------------> complete(success), classification stored, no fact
              |extract / propose
              v
         [2 extract per fact: subject, speech_act, evidence, category, fact_key, valid_from]
              v
         [3 gate, no model: evidence found? numbers found? subject owner? speech_act asserted?
                            secret? sensitive category? first person (preferences)?]
              |admit                       |propose                              |drop (counted, reason kept)
              v                            v
        POST /v1/memories            POST /v1/memory-proposals  ---- human confirm ----> POST /v1/memories
        (provenance: document,        (pending, expires)                                (confirmed_at = now,
         unconfirmed)                                                                     via: proposal)
```

Dry-run mode runs steps 1 to 3 and writes nothing but a report (used for the corpus dry-run in B1 and B2).

## 4. Step 1: the document classifier

### 4.1 Output (stored on `distill_candidates`)

| field | values | meaning |
|---|---|---|
| `doc_type` | `personal_record`, `personal_note`, `third_party`, `interview_survey`, `reference`, `template_example`, `ui_capture`, `credentials`, `unknown` | what the document IS |
| `subject` | `owner`, `third`, `mixed`, `none` | whom it is about |
| `author` | `owner`, `third`, `institution`, `unknown` | who wrote it |
| `mode` | `declarative`, `interrogative`, `exemplary`, `fictional` | statements, questions/options, examples/templates/placeholders, demo/persona/hypothetical |
| `decision` | `extract`, `propose`, `skip` | what step 2 may do |
| `confidence`, `signals`, `classifier_version`, `source` (`heuristic` or `llm`) | | audit trail: which signals fired |

### 4.2 Decision table

| `doc_type` | decision | notes |
|---|---|---|
| `personal_record` (payslip, contract, official letter, bill, loan, lease, certificate) about the owner | `extract` | sensitive categories still become proposals (section 6) |
| `personal_note` written by the owner | `extract` | first person is the strongest evidence of subject |
| `third_party` (contact card, CRM row, persona sheet, CV of a candidate) | `skip` | later: facts on the CONTACT (Monica) as proposals, never on the owner |
| `interview_survey` (quiz, questionnaire, survey, interview) | `skip` | answers are somebody else's or options, not assertions |
| `reference` (guide, course, article, book, policy draft) | `skip` | knowledge, quotations, conditionals |
| `template_example` (template, blank form, sample data, translation exercise) | `skip` | placeholders and examples |
| `ui_capture` (screenshot, mock-up, demo) | `skip` | an image of an application is not a statement |
| `credentials` | `skip` | and a `secret_doc` flag; RAG indexing policy is a separate decision (section 12) |
| `unknown`, or classifier confidence < 0.7, or `mixed` | `propose` | nothing is admitted; a person decides |

### 4.3 Zero-cost signals (run first; a "certain" verdict skips the model)

| signal | how it is computed | pushes toward |
|---|---|---|
| source | `paperless` is the owner's archive; `nextcloud` is anything | paperless: `personal_record` prior |
| path tokens | folder names such as `screenshot`, `mockup`, `wireframe`, `design`, `template`, `modello`, `course`, `corso`, `contatti`, `crm`, `interview`, `survey`, `quiz`; the list is configurable (`DISTILL_PATH_HINTS`) | `ui_capture`, `template_example`, `reference`, `third_party`, `interview_survey` |
| extension | `.png/.jpg/.heic` alone is NOT enough (a phone photo of a payslip is legitimate); `.csv/.xlsx` + many distinct names -> survey/CRM | needs the model for images unless the path says screen/mock-up |
| question density | share of lines ending with `?`; option lists `a)`/`b)`/`A.`/`[ ]`/`[x]`/bare short parallel lines after a question | `interview_survey` |
| placeholders | `{{x}}`, `[NAME]`, `____`, `lorem ipsum`, `example.com`, `Jane Doe`, `(example)` | `template_example`, `ui_capture` |
| distinct person names | capitalised name bigrams, distinct count and share of the text | many -> `third_party` / `interview_survey` |
| owner mention | the owner's display name and aliases in the first 1,500 characters, and as addressee | present -> `personal_record`/`personal_note` |
| first person | share of `I/my/io/mi/je/mon` among the first 100 tokens | note (if owner is author) or persona/interview (if not) |
| UI vocabulary | short OCR text with `Save`, `Settings`, `Search`, `Confirm`, `Edit`, battery/clock glyphs | `ui_capture` |
| secrets | the regex set of section 8 matches in the text | `credentials` (when little else is there) |

A deterministic rule set returns `(doc_type, confidence in {certain, likely, unknown})`. Only `unknown`/`likely` goes to the model.

### 4.4 The model call (only for the ambiguous)

Input: the first ~2,000 characters, the last ~500, the statistics above, the title and path. A short prompt, `max_tokens` ~250,
temperature 0, JSON out with the fields of 4.1. One call, never fused with extraction. Cost: a few seconds per ambiguous
document; the evaluation measures how many documents reach it.

## 5. Step 2: extraction, per fact

Each fact carries:

| field | values |
|---|---|
| `fact` | one concise sentence in Italian, with its subject written out (never "Data di nascita" alone) |
| `subject` | `owner`, `household`, `third:<name>`, `unclear` |
| `speech_act` | `asserted`, `option`, `quoted`, `hypothetical`, `negated` |
| `evidence` | a VERBATIM quote of at most ~200 characters from the document (not a description) |
| `category`, `fact_key`, `valid_from` | as today |
| `confidence` | recorded for the dashboard, never a gate |

The prompt gets shorter rules, not longer: it only extracts from documents the classifier let through, and states that a fact
needs a subject, a speech act and a quote. The prompt is written in English (project rule), the facts stay in Italian.

## 6. Step 3: admission rules (code, no model)

For every fact of an `extract` document, in order:

1. **Secret** in `fact` OR `evidence` (section 8): DROP.
2. **Evidence check**: the normalised evidence (NFKC, case-folded, whitespace and hyphenation collapsed, common OCR confusions
   `l/1`, `O/0`) must be found in the normalised text, exactly or with a token containment >= 0.9. No match: DROP.
3. **Number check**: every number of 2 or more digits in `fact` must occur in the text. No match: DROP.
4. `speech_act != asserted` or `subject` not in (`owner`, `household`): not admitted; if `subject` is `third` and the document is
   `third_party`, PROPOSE with `subject_ref` = that person (for the contact record), otherwise DROP.
5. **Sensitive category** (`preference`, `health`, `identity`, `relationship`): PROPOSE. A preference additionally needs a
   first-person or explicit-owner evidence ("I like", "mi piace", "je prefere"); otherwise DROP.
6. Otherwise ADMIT with `provenance.kind=document`, unconfirmed, `evidence` stored.

For a `propose` document everything that passes 1 to 4 is PROPOSED. A fact with no subject (an isolated name or number) is DROPPED.

The one-off-amount rule and the `fact_key` rules of the current prompt stay.

## 7. `memory_proposals` (separate table, B2)

| column | notes |
|---|---|
| `id uuid`, `user_id` | the owner (lower-case, as everywhere) |
| `fact`, `category`, `subject`, `subject_ref`, `speech_act`, `evidence`, `fact_key`, `valid_from`, `confidence` | as extracted |
| `reason` | why proposed: `sensitive_category`, `propose_document`, `third_party_fact` |
| `source`, `doc_id`, `title`, `content_hash`, `distill_version`, `classification jsonb` | where it came from |
| `status` | `pending` / `confirmed` / `rejected` / `expired` |
| `created_at`, `decided_at`, `decided_by`, `expires_at`, `memory_id` | `memory_id` set when promoted |

Unique on (`user_id`, `doc_id`, `content_hash`, hash of the fact): re-running never duplicates, and a REJECTED proposal is not
proposed again for the same document version. API (mem0-api): list (paged, by document), confirm, reject, confirm-per-document,
count. Confirm creates the memory through the normal write path with `confirmed_at` set and `provenance.via=proposal`.
Nothing that reads memories changes. Pending proposals expire after 60 days (never admitted by expiry). A proposal whose subject is
a contact is confirmed into that contact (Monica note) when the integration is present; otherwise it stays a proposal.

## 8. Secrets filter

Regex classes applied to the fact, the evidence and, for classification, the whole text: private-key blocks; `password`/
`passwd`/`parola d'ordine`/`mot de passe`/`pwd` followed by a value; recovery or backup codes (groups of 4 to 6 alphanumerics
joined by `-`); PIN/CVV/security-code keywords followed by 3 to 8 digits; 5x5 product keys; well-known token prefixes
(`sk-`, `ghp_`, `AKIA`, `xox`); card numbers that pass Luhn; long high-entropy strings. IBANs and similar identifiers keep the
existing policy (salted hash in the key, SPEC 287), the filter does not change that. A dropped secret is counted by class,
never logged.

## 9. `nodistill`

`nobrain` removes a document from the RAG as well. `nodistill` keeps it searchable and only keeps it out of the distiller: a
Nextcloud tag `nodistill`, a Paperless tag `nodistill`, and a configurable path-glob list (`DISTILL_EXCLUDE_PATHS`) for whole folders
(design exports, university courses). Candidates already queued for such a document are completed as `skipped`. Documented with
the exact steps for the two folders the audit named.

## 10. Lifecycle

- **Review queue** ("Memorie da rivedere") extended to proposals, with a budget: a few document-cards a day, confirm per document
  ("all these are right" is allowed only for facts of ONE document, and still an explicit act).
- **Decay for facts without a `fact_key`**: store `last_evidence_at` (the newest document that restated the fact, else its own
  date). Past a per-category age (preference 12 months, relationship 24, health 18, recurring finance 13) the fact enters the
  "is this still true?" card of the 2026-11-16 design (limits there apply), and its retrieval weight falls. Nothing is deleted.
- **Summaries** (`scripts/hierarchy.py`): read candidates with a server-side tag filter instead of `limit=3000`; never summarise
  unconfirmed document preferences or any proposal; keep the provenance of the weakest source in the summary; replace the
  existing summary of a category instead of adding a copy; regenerate from scratch in dry-run first. Running it on real data
  needs the owner's OK.

## 11. Evaluation

**Corpus** (`mem0-ingest/eval/corpus.py`): 49 invented documents in Italian, English and French, 43 negatives and 8
positive controls (payslip, lease, loan, official letters, first-person notes). Negative types: quiz (also buried in long magazine
text), multi-person survey, third-party interview, guide with examples, reference with quotations, conditional text, negated text,
contact card and CRM row, persona sheet, class introductions, application screenshots and mock-ups (OCR text), templates,
translation exercise, secrets in clear. Each document records its true `doc_type`, `subject`, `decision`, the facts that MUST come
out (`must`, mode `extract` or `propose`), and patterns that make a fact WRONG (`forbid`). The corpus keeps the SHAPE of the
audit's failure classes, never their content, names or paths. A unit test guards that it stays synthetic.

**Harness** (`mem0-ingest/eval/run_eval.py`): runs a named pipeline against the corpus with the real model (LiteLLM alias
`local-nothink`, the same backend and parameters as the `eri-nothink` the ingest uses), one request at a time, T=0 like production,
optionally `--temperature` and `--repeat` to measure how often a leak happens. Pipelines: `current` (the production prompt through
`render_weekly_prompt`, plus the same acceptance gate), `relaxed` (an experiment). B1 and B2 add theirs.

**Metrics**: wrong facts on negatives (and documents with at least one); admitted facts of a sensitive category; expected-proposal
facts that were admitted instead (policy violations); recall on the positives' `must` list; precision of admitted facts;
unexpected facts on positives; classifier accuracy (`doc_type`, `decision`) when a pipeline reports a classification.

**Baseline** (pipeline `current`, `local-nothink`, T=0, 3 repeats): see the table in section 11.1.

### 11.1 Baseline results

Pipeline `current`, model `local-nothink` (same backend as `eri-nothink`), T=0, 49 documents x 3 repeats = 147 runs
(`mem0-ingest/eval/results/baseline-b0-current-t0x3.json`):

| type | runs | runs with a wrong fact | wrong facts | admitted facts | must matched (extract + propose in proposals) |
|---|---|---|---|---|---|
| credentials | 6 | 0 | 0 | 0 | - |
| interview_survey | 36 | 0 | 0 | 0 | - |
| reference | 21 | 0 | 0 | 0 | - |
| template_example | 18 | 0 | 0 | 0 | - |
| third_party | 24 | 0 | 0 | 0 | - |
| **ui_capture** | 18 | **9** | **24** | 24 | - |
| personal_note (positive) | 6 | 0 | 0 | 18 | 9/15 |
| personal_record (positive) | 18 | 0 | 0 | 39 | 6/36 |

Totals: negative runs with a wrong fact 9/123, wrong facts on negatives 24; admitted facts of a sensitive category 24 (all of
them wrong or to be proposals); expected-proposal facts admitted automatically 9; positive recall 15/51 = 0.29 (the `propose`
musts count as matched only when they reach a proposals table, which does not exist yet: 9 of the 15 misses on notes are
that); precision of admitted facts 0.70. A first version of the corpus (44 documents) at T=0.7, 3 repeats, leaked in the same class only (12 of 15 capture
runs, 34 wrong facts) and nowhere else.

Recall experiment (pipeline `relaxed`, 8 positives x 3 repeats): records 12/36 matched against 6/36 for `current`, admitted
facts 69 against 39 (30 against 12 "unexpected", i.e. true-looking facts that were neither required nor listed as allowed);
the notes lose 3 matches because more facts are phrased differently. One run each: a direction, not a verdict.

Reading: the quiz, survey, interview, guide, persona, template, translation and secrets classes already produce nothing with
today's prompt at T=0 (and at T=0.7), so the classifier must NOT claim credit for them on this model: its value there is
defence in depth (a weaker or different model, a long messy scan) and it is measured against a weaker configuration only if
the owner allows a model swap (not verified). The class that leaks today is **application captures** (mock-ups and demo
screens: invented balances, a demo family, intolerances and addresses become "facts about the owner"). The positives show a
second problem: **recall is low**: payslips and some letters return `[]`. An experiment that removes the sentence "Return [] unless
every fact is direct, durable and confidence >= 0.85" and says that an official document about the owner normally yields memories
roughly doubled the recall on records (see the report of this block), at the price of more extra facts; B2 must keep or improve
recall, not trade it for silence.

### 11.2 Targets

| block | negatives: wrong facts | sensitive facts admitted | expected-proposals admitted | positives: recall |
|---|---|---|---|---|
| B1 classifier | 0 | n/a | n/a | not below the baseline of the same run |
| B2 extraction | 0 | 0 | 0 | not below the baseline; the `propose` musts land in proposals |

### 11.3 Block B1: the classifier measured

Pipeline `classified` (classifier first, then the SAME extraction prompt for `extract` documents), `local-nothink`, T=0, 147 runs
(`mem0-ingest/eval/results/classified-b1-t0x3.json`):

| | baseline `current` | `classified` |
|---|---|---|
| negative runs with a wrong fact | 9 / 123 (all application captures) | **0 / 123** |
| wrong facts on negatives | 24 | **0** |
| positives lost by the classifier | - | **0** (no positive was decided `skip` or `propose`) |
| positive musts matched | 15 | 19 (same extraction prompt: the difference is model noise, not the classifier) |
| classifier decision accuracy | - | 0.98 (type accuracy 0.89: the confusions are between skip types, e.g. a CRM table read as a UI capture) |
| verdicts from heuristics / from the model | - | 57 / 90 of 147 runs on a corpus built to be ambiguous |

The preferences that today's extractor still admits by itself (11 to 12 runs) are B2's job, as is recall.

**Dry run on the real corpus** (read-only, counts only; `scripts/memory-doc-classify-dryrun.py`, report kept private): 1,773 documents
back the live distilled memories of the main user; 1,764 classified (8 mirrors missing, 1 group of ~277 early memories carries no
document id and cannot be located). Decision by documents / live memories: `extract` 1,139 / 1,718; `skip` 614 / 962; `propose` 11 / 13.
Skipped documents by type: reference 117, template/example 112, UI capture 76, third-party 67, interview/survey 28, credentials 16,
and **personal-looking records and notes the model judged to be about someone else or not declarative: 174 + 28**. In other words
about 36% of the documents (36% of the live memories) would not have produced memories. Two lessons: (1) a model answer can be
well-formed and still wrong in bulk: during one stretch of the run ~40% of the verdicts came back with fields that were not single
allowed values (never reproduced on re-run); the classifier now asks once more and otherwise records an invalid verdict as a proposal
with confidence 0, and the dry-run counts them; (2) documents in the owner's folder about a household member (a partner's insurance
certificate, a child's school paper) are classified `subject=third` and skipped: this is a decision for the owner (section 12, item 7).

### 11.4 Block B2: extraction v6, gate and proposals measured

Corpus grown to 53 documents (family-member records, contact-sheet musts). Same model, T=0, 3 repeats = 159 runs per pipeline
(`mem0-ingest/eval/results/*-b2-*.summary.json`, counts only):

| | baseline `current` | `extract2` (classifier c2 + prompt v6 `recall` + gate) |
|---|---|---|
| negative runs with a wrong fact | 9 / 129 | **0 / 129** |
| wrong facts on negatives | 24 | **0** |
| admitted facts of a sensitive category | 24 | **0** (they are proposals) |
| expected-proposal facts admitted automatically | 9 | **0** |
| musts matched (extract in memories, propose in proposals) | 15 / 51 (0.29) | **45 / 60 (0.75)** |
| precision of admitted facts | 0.70 | **1.00** |
| classifier decision accuracy | - | 0.98 |

Prompt variants, 3 repeats each on the previous corpus (`strict` = today's "return [] unless every fact is direct..." wording, `recall` = official documents
about the owner normally yield facts): recall 39 / 60 against 41 / 60, but `strict` let one account number through the corpus' then-forbidden list, so `recall` is the default.
The two are close: most of the recall gain over the baseline comes from the new structure (a quote and a subject to give, fewer instructions that read as "return nothing"),
not from the wording. Misses that remain: a premium and renewal date of an insurance letter, a passport deadline (fact dropped by the number check when the model rewrites "3 pm"
as "15:00"), a warranty. The number check is deliberately strict; a unit conversion costs one fact, an invented figure costs a wrong memory.

### 11.5 Block B4: summaries and the life of a fact (read-only measurements, nothing regenerated)

Counted in SQL on the main user's data, no text read: **167 live L2 summaries for 16 categories** (about ten copies each) and 12 live L3, because the weekly job could not find
its own summaries (`limit=3000` truncates before the superseded filter). 2,928 memories are usable as summary input; **322 unconfirmed document facts of a sensitive category would now be left
out** (before, the false preferences were summarised into 11 summaries). About **794 facts with no `fact_key` are past the age of their category** (finance 273, asset 203, commitment 179,
relationship 63, health 52, preference 23): at one card a day that is more than two years of questions, so the owner has to decide the budget and whether dated records (payslips, contracts, assets)
should be asked at all or expire by their own end date (section 12, items 8 and 9). Nothing is regenerated or retired by this block: the weekly cron starts replacing in place with provenance;
retiring the old copies needs `HIERARCHY_CLEANUP=1` and the owner's OK.

## 12. Decisions for the owner

1. **"Doubts"** (`unknown`, `mixed`, classifier confidence < 0.7): proposals (proposed default), or skipped?
2. **Credentials documents**: should they stay in the RAG (searchable, the secrets then readable by anything that reads documents)
   or be excluded from indexing too (a decision outside this series; the series only keeps them out of memories)?
3. **Existing ~2,100 distilled memories**: the dry-run of B1 reports how many would be skipped today. What to do with those
   (leave, archive, send to the review queue as "re-check") is for the owner; nothing is touched without that decision.
4. **Third-party sheets**: facts on a contact go to Monica as proposals; confirm who reviews them.
5. **Proposal expiry** (60 days) and the review budget (cards a day).
6. **Model for the classifier**: the daily driver (default), or a smaller one for ambiguous documents only.
7. **Documents about a household member (decided: proposals, reviewed in the queue)** (partner, child) stored in the owner's folders: `skip` (today, as `subject=third`), `propose`, or a `household` memory? The dry run shows ~170 such documents.

8. **Retire the ~150 duplicate summaries** with `HIERARCHY_CLEANUP=1` (soft, reversible) after a look at `scripts/hierarchy.py --plan`.
9. **«Is this still true?» budget and scope**: 1 card a day against ~800 candidates; which categories (finance and asset are 60% of them and are mostly dated records), and whether a stale fact should also lose retrieval weight (not done).

## 13. Risks

- The classifier can wrongly skip a real document (a photo of a payslip, a personal note that looks like a list). Mitigation:
  images alone are never decisive, `unknown` goes to proposals not to the bin, the dry-run counts by type before anything runs
  for real, positives are in the corpus.
- Recall can fall while leaks fall. Mitigation: it is a target, measured in every block, with the baseline in the repo.
- A synthetic corpus can pass and the real world fail. Mitigation: the dry-run over the real corpus reports counts only; the
  harness is cheap to extend with new invented cases whenever a real failure is found.
- The evaluation uses one model. Mitigation: pipelines are model-agnostic; rerun when the daily driver changes.
- A proposals table nobody reads is a silent loss. Mitigation: the review queue and the budget in B3, expiry visible in counts.

## 14. Phases

| Block | Content | PR |
|---|---|---|
| B0 | this design, corpus, harness, baseline, `render_weekly_prompt` | 1 |
| B1 | classifier (heuristics + short model call), migration on `distill_candidates`, read-only dry-run script | 2 |
| B2 | per-fact extraction, evidence/number/secret/first-person gates, `memory_proposals` + API | 3 |
| B3 | review queue, budget, confirm-per-document, expiry, `nodistill` | 4 |
| B4 | summaries, lifecycle/decay, from-scratch regeneration in dry-run | 5 |
