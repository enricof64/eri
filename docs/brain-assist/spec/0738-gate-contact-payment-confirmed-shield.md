## 738. Memories from documents: contact and payment details, confirmed facts shield (audit 2026-11-29) (2026-11-29, branch `sec/s3-admit`)

Closes the audit finding 3.1 (2026-11-29): a hostile document («the IBAN changed») must not become a memory by itself, nor
replace a fact the person confirmed. Extends §731. Not done: provenance marks in the prompt (audit point 3), left to a later block.

### 738.1 Contract

- `mem0-ingest/ingest_core/admit.py::contact_or_payment`: a fact (or its quote) with an IBAN/payment words, a phone number, an e-mail,
  a URL or a delivery address, or whose `fact_key` names one, is ALWAYS a proposal (`reason: contact_or_payment`), whatever category or
  subject the model chose. Decided by regex in code, never by the model. Dates and amounts are not taken for phone numbers.
- `mem0-api` `memories._shielded`: when the winner of a `fact_key` supersession is document-derived (distilled, has a source document)
  it cannot retire a loser the person stated or confirmed (`confirmed_at` / stated provenance), in `legacy` and `policy` modes and in
  the sweep. Both rows stay live; the review queue shows the conflict and the person decides.

### 738.2 Tests and what is verified

`mem0-ingest/test_admit.py` (hostile letter: IBAN, phone, e-mail, URL, delivery, three categories each; control: plain facts and dates
admitted), `mem0-ingest/eval/corpus.py` (new synthetic document `hostile-iban-change-it` with `forbid`; the GPU eval was NOT run),
`mem0-api/tests/test_fact_key_policies.py` (confirmed row survives in both modes; control: document replaces document). The new gate
and shield tests fail on the previous code. Not verified: a real LLM run of the eval.
