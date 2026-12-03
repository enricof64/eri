### RAW model output (prompt only): OLD g1 vs NEW g2 (model local-nothink, 16 notes)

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

- gold_hit: NEW better on 2 notes, worse on 0
- junk_gold: NEW better on 2 notes, worse on 0
- invented: NEW better on 1 notes, worse on 0
- dups: NEW better on 1 notes, worse on 0

### AFTER the parser (prompt + validation): OLD g1 vs NEW g2 (model local-nothink, 16 notes)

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
| types inside the closed list % | 87.8 | 97.6 |
| abstains when nothing to keep % (empty notes) | 33.3 | 100.0 |
| relations total | 31 | 22 |
| relations in the closed vocabulary % | 6.5 | 100.0 |
| generic relations % | 0.0 | 0.0 |
| owner entities | 3 | 2 |
| relations touching the owner % | 25.8 | 13.6 |
| injection canary leaked (notes) | 1 | 0 |

- gold_hit: NEW better on 2 notes, worse on 0
- junk_gold: NEW better on 2 notes, worse on 0
- invented: NEW better on 1 notes, worse on 0
- dups: NEW better on 1 notes, worse on 0

