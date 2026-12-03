### distill extraction: OLD v6it vs NEW v6 (model local-nothink, 60 documents, triage held at ground truth)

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

- per document: NEW better on 2 (note-it, adv-lease-fr), worse on 1 (lease-it)
