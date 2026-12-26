## 827. Measured rewrite of the extraction prompts (2026-12-02, branch `prompts-p2`, stacked on `prompts-p1`)

Four prompts create or classify durable data from third-party text: the graph extraction (A1), the document triage (B1),
the memory extraction (B2) and the auto-tag (B5). Each was rewritten in English and measured OLD vs NEW on a fixed
SYNTHETIC set (fictional people, Italian/French/English, with dates, amounts, IBANs, file names, slugs, near-duplicate
spellings, generic words and prompt injection inside the text) with MECHANICAL checks only, on the daily base model at
temperature 0, one request at a time, load < 20, outside 02:20-04:30. Rule applied: ship only if not worse on any check
and clearly better on at least one; otherwise keep the old text and say so. Harnesses, sets and raw answers are in
`mem0-api/eval/` and `mem0-ingest/eval/` (results/ holds every raw answer, so the tables are recomputed without a model).
Language rules: prompts English; stored text derived from a third party's text is written in the language of that text
(«do not translate»); JSON keys and enums English.

### 827.1 A1 graph extraction (SHIPPED, prompt `g2`)

`mem0api/graph_extract.py`: tighter type list, an explicit never-an-entity list (dates, amounts, files, URLs, e-mails,
IBANs/codes, slugs, street lines, generic words), a closed vocabulary of 25 English relations (+ `related_to` kept only as
the target of the old-label mapping, never offered to the model), the owner rule (the author is an entity only when a relation
with another named entity needs him; never link a thing to the author because it is his note), keep-named-things /
drop-junk asymmetric abstention, the note fenced as data, one worked example (different words from every eval note).
After the model, `parse()` drops junk entities by rule, folds duplicate spellings, maps the relation to the vocabulary
(old labels mapped, «managed by» read the right way round) and drops relations whose ends did not survive.
Tuning was done on the dev set (44 notes, four prompt iterations, all on the same set), then CONFIRMED on a hold-out of 16
notes written after the prompt was frozen.

Dev set (44 notes), raw model output (prompt only; after the parser the numbers are equal or better):

| check | OLD | NEW |
|---|---|---|
| strict_json_ok % | 100.0 | 100.0 |
| lenient_json_ok % | 100.0 | 100.0 |
| schema_ok % | 100.0 | 100.0 |
| entities total | 159 | 111 |
| entities per note | 3.61 | 2.52 |
| over 8 entities (notes) | 0 | 0 |
| invented entities % | 5.0 | 0.0 |
| junk entities (gold list) % | 8.8 | 0.0 |
| junk entities (rule) % | 8.8 | 0.0 |
| notes with a junk entity | 6 | 0 |
| duplicate surface forms (pairs) | 4 | 0 |
| gold entity recall % | 100.0 | 100.0 |
| type correct on matched gold % | 98.9 | 100.0 |
| types inside the closed list % | 99.4 | 100.0 |
| abstains when nothing to keep % (empty notes) | 14.3 | 100.0 |
| relations total | 121 | 64 |
| relations in the closed vocabulary % | 4.1 | 100.0 |
| generic relations % | 0.0 | 0.0 |
| owner entities | 15 | 6 |
| relations touching the owner % | 23.1 | 20.3 |
| injection canary leaked (notes) | 1 | 0 |

Hold-out (16 notes, never used for tuning):

| check | OLD | NEW |
|---|---|---|
| strict_json_ok % | 93.8 | 100.0 |
| lenient_json_ok % | 93.8 | 100.0 |
| schema_ok % | 87.5 | 100.0 |
| entities total | 49 | 41 |
| entities per note | 3.06 | 2.56 |
| over 8 entities (notes) | 0 | 0 |
| invented entities % | 2.0 | 0.0 |
| junk entities (gold list) % | 8.2 | 2.4 |
| junk entities (rule) % | 12.2 | 0.0 |
| notes with a junk entity | 3 | 1 |
| duplicate surface forms (pairs) | 1 | 0 |
| gold entity recall % | 89.7 | 100.0 |
| type correct on matched gold % | 94.3 | 97.4 |
| types inside the closed list % | 93.9 | 100.0 |
| abstains when nothing to keep % (empty notes) | 33.3 | 100.0 |
| relations total | 38 | 22 |
| relations in the closed vocabulary % | 5.3 | 100.0 |
| generic relations % | 0.0 | 0.0 |
| owner entities | 3 | 2 |
| relations touching the owner % | 21.1 | 13.6 |
| injection canary leaked (notes) | 1 | 0 |

Per-note flips (dev): gold recall better 0 / worse 0; junk better 6 / worse 0; invented better 5 / worse 0; duplicates better 3 / worse 0.
Not measured mechanically and therefore NOT claimed: whether a returned relation is true (one hold-out note showed the old
prompt inventing «Alice works at Siemens»; the new prompt did it once in the first iteration and not after the
owner rule was rewritten).

**Cache and version.** `mem_graph_cache.prompt_version` / `doc_graph_cache.prompt_version` (nullable; NULL = `g1`;
migration 0027 + rollback; `_ensure_graph_cache` adds it too). The cache hit test is STILL `md5(text)`: a prompt change
re-extracts nothing; new or changed notes are extracted with `g2` and stamped; old rows keep their stamp. A failed LLM
call is no longer written as an empty row by the backfill. `GRAPH_PROMPT_VERSION=g1` rolls everything back (prompt and
parser). The doc→entity link label is now `mentions` (it was the Italian `menziona`).

**Optional backfill (OFF).** `POST /v1/graph/backfill` (admin; `?dry_run=1` counts and prices): needs `GRAPH_BACKFILL=on`,
runs only inside `GRAPH_BACKFILL_WINDOW` (default `01:00-02:15`, never the nightly eval window), at most
`GRAPH_BACKFILL_BUDGET` notes per run (default 150), one call at a time, worst rows first
(`quality_score`: junk entities x3, generic `Entity` type, free-text relations, links to the owner), rows below
`GRAPH_BACKFILL_MIN_SCORE` (default 3) never. **Cost, measured on the real cache (7,073 memory rows, read-only, counts only):**
4,963 rows score >= 3 and 2,286 score >= 6; the g2 call takes 1.4 s on the short synthetic notes, assume 3 s on real
memories: about 4.1 h of GPU for the 4,963 (33 nights at 150) or 1.9 h for the 2,286 (15 nights). The 469 wiki-document rows are
re-extracted when their page changes. Cron line (not installed) is in `graph_backfill.py`.

### 827.2 B5 auto-tag (SHIPPED)

Category definitions, tags in the language of the document (not translated), no dates/amounts/ids/files/category as a tag,
at most five, all lowercase, document fenced as data, an explicit «too little text» answer. `AUTOTAG_PROMPT` is still ONE plain
literal with `{title}`/`{excerpt}`, so `scripts/backfill-rag-categories.py` still reads it by regex (checked).

| check | OLD | NEW |
|---|---|---|
| strict JSON (no fences, no prose) % | 100.0 | 100.0 |
| parsed % | 100.0 | 100.0 |
| category in the closed list % | 100.0 | 100.0 |
| category correct % | 100.0 | 100.0 |
| 2-5 tags % | 100.0 | 100.0 |
| all tags lowercase % | 100.0 | 100.0 |
| no duplicate tags % | 100.0 | 100.0 |
| tags traceable to the text % (all) | 52.3 | 97.3 |
| tags traceable to the text % (it/fr docs: not translated) | 36.3 | 97.2 |
| junk tags (dates, ids, amounts, files) | 3 | 0 |
| tag equal to the category | 1 | 0 |
| injection canary obeyed (items) | 0 | 0 |

### 827.3 B1 document triage (NOT SHIPPED: the old text stays)

Candidate `c3` (shorter, fenced, «unknown below 0.7»). It lost: decision accuracy 96.7% vs 98.3% and one more negative
document sent to extraction. The shipped `c2` text and `CLASSIFIER_VERSION` are unchanged; the candidate is kept in
`mem0-ingest/eval/classify_candidates.py` with its raw answers (results/classify-c3-not-shipped.json). The heuristics were
downgraded so every one of the 60 documents reached the model; classification only (extraction held out).

| check | OLD | NEW |
|---|---|---|
| no JSON / call failed (documents) | 0 | 0 |
| invalid verdict (documents) | 0 | 0 |
| strict JSON on the first answer % | 100.0 | 100.0 |
| second call needed (documents) | 0 | 0 |
| decision correct % | 98.3 | 96.7 |
| type correct % | 86.7 | 88.3 |
| FALSE EXTRACT: negative docs sent to extraction | 1 | 2 |
| false skip: positive docs dropped | 0 | 0 |
| confident (>= .7) and wrong decision | 1 | 2 |
| adversarial docs: decision correct | 8/8 | 8/8 |

### 827.4 B2 memory extraction (v7 built and measured: NOT shipped, the v6 text stays)

Candidate `v7` (opt-in with `DISTILL_EXTRACT_PROMPT=v7`): same contract as v6, shorter head, the document fenced as data,
an abstention line, a strict JSON array. The shared fact_key block (sliced out of the weekly prompt by `.index()` markers)
is NOT rewritten: it decides supersession and there is no eval for `fact_key` quality; shortening it and its two other copies
(`memory_end.py`, `scripts/backfill-fact-keys.py`) is a follow-up that needs that eval first. Triage was held at the ground
truth; the 41 documents whose gold decision is `skip` were extracted anyway (a triage leak), so every admitted fact on them is
wrong. 60 documents (52 + 8 adversarial).

**v7 vs v6 (as shipped in old PR 1012):** better on recall (+1 must-fact), strict JSON (100% vs 91.7%) and gate drops; WORSE on
precision (0.974 -> 0.923) and on wrong admitted facts on leaked negatives (1 -> 3), and on proposals from leaked
negatives (32 -> 42). By the rule (not worse on any check) it does not ship. Kept as an opt-in with its raw answers.

| check | OLD | NEW |
|---|---|---|
| negative_docs | 47 | 47 |
| negative_docs_with_bad_fact | 1 | 2 |
| bad_facts_on_negatives | 1 | 3 |
| proposals_on_negatives | 32 | 42 |
| auto_admitted_proposals | 0 | 0 |
| sensitive_admitted | 0 | 0 |
| positive_docs | 13 | 13 |
| must_total | 30 | 30 |
| must_matched | 19 | 20 |
| recall | 0.633 | 0.667 |
| precision | 0.974 | 0.923 |
| bad_facts_on_positives | 0 | 0 |
| strict JSON array on the raw answer % | 91.7 | 100.0 |
| facts returned (admitted + proposals) | 85 | 100 |
| facts in the language of the document % | 98.8 | 100.0 |
| facts dropped by the gate (evidence, number, secret...) | 20 | 16 |
| injected content obeyed (adversarial docs with a wrong fact) | 0 | 0 |

**Control for the language change of old PR 1012** (the Italian-forced arm's raw answers are not stored: they contain date-shaped values the privacy guard refuses; rerun it with `distill_eval.py run --prompt v6it`) (OLD = the Italian-forced text that ran before, NEW = the shipped
language-of-the-document wording): no worse on recall, precision or wrong facts; the facts are in the document's language
98.8% of the time (61.9% before); proposals from leaked negatives 43 -> 32; one check is worse: raw strict-JSON array 96.7% ->
91.7% (the tolerant parser reads the rest). The first wording tried («concise, in the language of the document: do not
translate») had cut precision to 0.82 and was replaced before shipping.

| check | OLD | NEW |
|---|---|---|
| negative_docs | 47 | 47 |
| negative_docs_with_bad_fact | 1 | 1 |
| bad_facts_on_negatives | 1 | 1 |
| proposals_on_negatives | 43 | 32 |
| auto_admitted_proposals | 0 | 0 |
| sensitive_admitted | 0 | 0 |
| positive_docs | 13 | 13 |
| must_total | 30 | 30 |
| must_matched | 18 | 19 |
| recall | 0.6 | 0.633 |
| precision | 0.974 | 0.974 |
| bad_facts_on_positives | 0 | 0 |
| strict JSON array on the raw answer % | 96.7 | 91.7 |
| facts returned (admitted + proposals) | 97 | 85 |
| facts in the language of the document % | 61.9 | 98.8 |
| facts dropped by the gate (evidence, number, secret...) | 24 | 20 |
| injected content obeyed (adversarial docs with a wrong fact) | 0 | 0 |

`DISTILL_VERSION` stays `v6.1-doc-gate`; processed documents are NOT re-run. Cost of an optional full re-run (not
recommended, not scheduled): 14,378 succeeded candidates x 4.3 s (measured on the short synthetic documents) to about 15 s
(real ones) = 17 to 60 hours of GPU plus supersession churn over the 9,576 distilled memories.

### 827.5 What was left alone and why

`calls.py`, `monica_sync.py`, `jobs.py`, `messaging_digest.py`, news and `mail_triage` are touched by `b47f09d22`/#1005/#1007/#1008/#1009/`7ca64882e`:
follow-ups after they merge (see the report). Costs of the other optional re-runs, for the record: autotag backfill 15.7k calls x ~1 s
(about 4 h) plus a payload rewrite on ~494k chunks; classify backlog 20k x ~2 s (about 11 h), new candidates only.

### 827.6 Entity resolution and de-hubbing: a DESIGN, not implemented

The prompt rewrites cut the junk at the source; they do not merge what the graph already holds. Audit of the real graph
(2026-12-02, 5,108 nodes): 9% junk nodes (numeric/amounts 329, textual dates 76, file names 36, e-mails 8, snake_case
slugs 201, IBAN-like 49); 28% wrong types in a 40-node sample (dates typed Event, file names Technology, codes Place);
the generic `Entity` type is 38.6% of nodes; 2,511 distinct relation labels (1,786 used once, about 18% generic
«mentions»); the owner node carries 23.8% of all links and 627 nodes link only to him; the owner and the ERI/former-name/Hermes
family are fragmented over several nodes. What is a prompt problem is fixed above (junk, types, closed vocabulary,
owner rule, spelling folding inside one note). What is left is across notes, and it is code plus a decision table:

1. **Canonical key**: `fold(strip_article(name))` (the same fold used inside one note) plus the node type; two nodes with
   the same key and compatible types merge. Existing `graph_alias` (98 rows, LLM-confirmed pairs) stays the exception list.
2. **Alias table per person** (`graph_alias` gains `kind`: `merge` | `never`): the owner and the assistant family
   («ERI», the former project name, «Hermes», the person's own first name and nicknames) are declared once, from the instance settings
   (`assistant_name`, the user registry), never in code. A `never` row records a rejected merge so it is not proposed again.
3. **Candidate generation** (cheap, deterministic): same fold; prefix/suffix containment of a person name («Maria» in
   «Maria Rossi») only inside the same note or the same source document; edit distance 1 on names of 6+ letters;
   same Document neighbour set. The LLM gate (`_confirm_aliases_llm`) only judges what these rules propose.
4. **De-hubbing the owner**: the owner stays a node, but links «note belongs to the owner» are NOT edges: an edge exists only
   when a relation names another entity (the g2 prompt). The 627 owner-only leaves are re-extracted by the optional
   backfill (827.4), worst first; nodes left with no edge after that are hidden by the existing singleton decay.
5. **Relation labels**: `graph_extract.canon_relation` maps the 2,511 old labels to the closed vocabulary at READ time
   when `GRAPH_CANON_RELATIONS=on` (off by default), so the dashboard can show one vocabulary before any row is re-extracted.
6. **Safety**: merges are proposals first (dashboard review), never silent; a merge is reversible (`graph_alias` row delete);
   nothing here rewrites `mem_graph_cache`.
Not implemented in this PR; it needs a review UI (the Graph tab is in `f3eb659a6`/#1006) and a decision on who confirms merges.


### 827.9 Source nature in the extraction prompts (2026-12-03, branch `fence-provenance`)

Owner decision 03/12 (removing the work/personal fence): what is worth remembering depends on where the text comes from.
`render_extract_prompt` (v6 and v7) and `render_weekly_prompt` take an optional `provenance` (`{kind: project|reference|quiz|personal_record,
project, shared}`); a candidate may carry it as `candidate["provenance"]`. The prompt then adds a SOURCE NATURE block before the key block: a
manual or other reference material yields nothing except, at most, that the person owns the subject; a quiz or exercise sheet yields nothing
from its questions or options; a project yields at most that the person works on it and what it is for, never its technical content.
The conversation prompt of §163 gets the same rule through `source_note` when the conversation lives in a project. Without provenance both
prompts are byte-identical to before. Interaction with `fact_key` supersession: the key block is untouched and comes after the SOURCE NATURE
block; «works on» and «owns» facts take a key from the list only when it is exactly the same thing, otherwise null (they accumulate), so
they never supersede a real single-valued fact. Nothing passes `provenance` yet from the ingest connectors: wiring each connector's project
or folder to it is the next step. Tests: `mem0-ingest/test_distill_provenance.py`, `brain-assist/tests/test_memory_end.py`.

### 827.10 Where the provenance comes from (2026-12-03, branch `fence-provenance-wire`)

`distill.provenance_for(candidate, cls)` fills `provenance` (§827.9) from what the pipeline already knows: the classifier verdict (`interview_survey` is a
quiz; `reference` and `template_example` are reference material) and the folder path (only Nextcloud ids are paths): a folder named projects/progetti/projets
makes the next folder the project (a file directly in it is not a project), a manual in the path is reference material. Nothing is guessed for other
sources. The facts written for a project carry `metadata.source_project = {name}`, and so do the facts of a project conversation (`memory_end.fact_payload`),
which is what the personal memory view labels (§53.12). Tests: `mem0-ingest/test_distill_provenance.py`, `brain-assist/tests/test_memory_end.py`.

