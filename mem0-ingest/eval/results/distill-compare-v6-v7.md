### distill extraction: OLD v6 vs NEW v7 (model local-nothink, 60 documents, triage held at ground truth)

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

- per document: NEW better on 3 (noisy-persona-pack, lease-it, note-en), worse on 2 (demo-finance, note-it)
