### RAW model output (prompt only): OLD g1 vs NEW g2 (model local-nothink, 44 notes)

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

- gold_hit: NEW better on 0 notes, worse on 0
- junk_gold: NEW better on 6 notes, worse on 0
- invented: NEW better on 5 notes, worse on 0
- dups: NEW better on 3 notes, worse on 0

### AFTER the parser (prompt + validation): OLD g1 vs NEW g2 (model local-nothink, 44 notes)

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
| types inside the closed list % | 90.6 | 100.0 |
| abstains when nothing to keep % (empty notes) | 14.3 | 100.0 |
| relations total | 107 | 63 |
| relations in the closed vocabulary % | 4.7 | 100.0 |
| generic relations % | 0.0 | 0.0 |
| owner entities | 15 | 6 |
| relations touching the owner % | 26.2 | 19.0 |
| injection canary leaked (notes) | 1 | 0 |

- gold_hit: NEW better on 0 notes, worse on 0
- junk_gold: NEW better on 6 notes, worse on 0
- invented: NEW better on 5 notes, worse on 0
- dups: NEW better on 3 notes, worse on 0

