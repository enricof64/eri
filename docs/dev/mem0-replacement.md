# Replacing mem0 in eri-brain-api (executive plan)

**Decision (19/12):** mem0 goes now, in Python. It does not wait for a Rust data plane.

**Status:**
- Step 0, the reads, is done in data-plane item 0.4.
- Step A, the writes that need no model, is in this PR, behind a flag.
- Step B, our own extraction, is in the code behind `MEMORY_EXTRACT=ours` (default `mem0`): the extractor, its versioned prompt (`brain_api/enrich/prompts.py`, `x1`) and the routing are done and unit-tested with a stubbed model. The quote check (`brain_api/memory_verify.py`) and the evaluation harness (`eri-brain-api/eval/memory_eval.py`, 55 synthetic cases in English, Italian and French, 10 of them deliberately messy: typos, run-ons, mixed languages) are in. **Not done:** the live run of the gate with a real model (it needs a burst of calls: section 4), and the deploy-time pieces below.
- Steps C and D are below and have time gates (7 days in production, then one release): no default flipped, no `mem0ai` removed, no table dropped.

## 1. What mem0 does for ERI today

eri-brain-api runs mem0ai 2.2.1 with three pieces:
- the `pgvector` store on the table `mem0_memories(id uuid, vector vector(1024), payload jsonb)`;
- the OpenAI-compatible embedder (`EMBED_MODEL` through LiteLLM);
- the OpenAI-compatible LLM (the batch role).

spaCy is not installed, so mem0's lemmatiser and entity extraction are off:
- `text_lemmatized` is the text itself;
- no entity store is written.

| Use | Call sites | Needs a model | Status |
|---|---|---|---|
| read one, list, search | `memories.py`, `ask.py`, `graph.py`, `memory_review.py`, `mounts.py`, `beliefs.py`, `history.py`, `lifecycle.py` | embedder (search) | **done in 0.4**: `brain_api/memory_sql.py`; `MEMORY_READS=mem0` rolls back |
| add verbatim (`infer=False`) | journal and its audio, sessions, capture lessons, memory end, distillation, onboarding, `POST /v1/memories` with `infer:false` | embedder | **step A, this PR**: `MEMORY_WRITES=sql` |
| update text and/or metadata | sessions, lifecycle, `PATCH /v1/memories/{id}`, memory review, retention | embedder | **step A** |
| delete, delete all | `DELETE /v1/memories…`, erase | none | **step A** |
| add with extraction (`infer=True`) | `POST /v1/memories` with `infer:true` (brain-assist `remember`, the ERI CLI) | **LLM** + embedder | step B (extractor in code, gate and queue pending) |
| change log (SQLite `history.db` in the container) | written by mem0, read by no route; the erase path purges it | none | dropped at step C |
| `mem0migrations` table | mem0's own bookkeeping (0 rows in production) | none | dropped at step D |

Production volumes (19/12):
- `mem0_memories`: 15,844 rows, 208 MB. Of these, 10,257 have no `type`, 5,389 are `journal`, 187 `coding_session` and 11 `coding_lesson`.
- `mem_graph_cache`: 6,813 rows.

## 2. Schema: unchanged

The replacement keeps the table, the columns, the indexes and the payload format.

**The payload a write stores** (mem0's, field by field; pinned by the `write_*` cases of `shared/memory-golden/mem0-2.2.1.jsonl`):

| Key | Value |
|---|---|
| `data` | the text |
| `hash` | `md5(data)` hex. `mem_graph_cache.content_hash` and the supersession code compare it |
| `created_at`, `updated_at` | UTC ISO-8601 with offset. A `created_at` given in the metadata is kept; `updated_at` equals it on add |
| `text_lemmatized` | the text (what mem0 writes without spaCy). The GIN index of the keyword leg is on it |
| `user_id`, `agent_id`, `run_id` | from the call's parameters only. The same keys in the metadata are dropped, as is `actor_id` |
| `role`, `actor_id` | from the message (`actor_id` = its `name`) |
| `expiration_date` | `YYYY-MM-DD` when given. Reads hide the row after that day |
| everything else | the caller's metadata, at the top level (`type`, `tags`, `fact_key`, `provenance`, `trust`, `project`…) |

Consequences:
- **No data migration** for memories, vectors or the graph cache. Rows written by mem0 and by the SQL path are indistinguishable, so the two can alternate (the flag can go back and forth).
- **Ids stay** `uuid4`.
- **Vectors stay those of the same embedder model and dimensions.** The SQL path reads mem0's embedder configuration (`store.config`).
- **Renaming the table** (`mem0_memories` → `brain_memories`) is NOT part of this plan. It would be a migration plus a view, for a name only. Decide it after step D.

## 3. Reads and writes in SQL (steps 0 and A)

`brain_api/memory_sql.py` holds:
- the three reads (0.4);
- `add` (`infer=False`), `update`, `delete`, `delete_all`.

`store.memory` is a stand-in that sends each call to SQL or to mem0:

| Switch | Default | Effect |
|---|---|---|
| `MEMORY_READS` | `sql` | `mem0` sends get, list and search back to mem0 |
| `MEMORY_WRITES` | **`mem0`** (unchanged) | `sql`: add without extraction, update and delete in SQL. `add(infer=True)` still goes to mem0 |

Anything the SQL path does not implement goes to mem0 by itself (`NeedsMem0`):
- operator filters;
- `rerank` and `explain`;
- messages with images;
- extraction.

Differences from mem0, all deliberate:
- **A text update writes the vector and the payload in one statement.** mem0 used two statements in one transaction; the end state is the same.
- **A metadata-only update does not call the embedder.** mem0 re-embeds the unchanged text; the vector would be identical.
- **`delete_all` is one `DELETE`** where mem0 deletes row by row. Same end state.
- **mem0's SQLite change log is not written.** Nothing in ERI reads it (`git grep '\.history('` finds nothing).
  - Deleting a memory and the erase path still purge it.
  - When mem0 is not loaded, they open the log as the file it is (`$MEM0_DIR/history.db`), or report it as unreachable when there is none. Purging never loads mem0.
- **The retention purge of an audio diary embeds its summary with the SQL path's embedder** (same model and dimensions), not through mem0.

## 4. Extraction without mem0 (step B): the `eri-brain-enrich` job

**What mem0 2.2.1 really does (read from its source, corrected 21/12).** `add(infer=True)` is ADD-only:
1. it reads the last messages of the session and the 10 nearest memories;
2. it makes one LLM call with its own prompt, which returns new facts only;
3. it adds them (an exact md5 duplicate is skipped). It never updates, retires or deletes an existing memory.

The ADD/UPDATE/DELETE prompt is still in the library's file but nothing calls it. Contradictions were always resolved by ERI's own `fact_key` rules afterwards, in the routes. An earlier version of this plan said mem0 returned ADD/UPDATE/DELETE operations: that was wrong.

**Product rule:** when a new fact contradicts an old one, the old one is KEPT and marked superseded (never deleted). The extractor therefore has no DELETE operation: explicit forgetting stays on `DELETE /v1/memories/{id}`. UPDATE is for the same fact, refined; a changed value is a SUPERSEDE: the new fact is written as a new row and the old row is stamped exactly like a fact-key loser (`tags += superseded`, `superseded_by`, `superseded_at`, plus `superseded_rule: "extract"`), so history, beliefs and the fact-key tools read it unchanged and search hides it. The provenance shield of the fact-key rule applies: a document-derived fact may not retire what the person stated or confirmed (both stay live; the review queue shows the conflict). The superseding fact is an `ADD` for every consumer; its result item also carries `supersedes`, `previous_memory` and `superseded` (additive fields, the route logs the trail line `SUPERSEDE: "old" → "new"`).

Our replacement:
- **Our prompts, versioned in the repo.**
  - In English, per the prompt-language rule; the reply language comes from the person.
  - The prompt and its schema live in `brain_api/enrich/prompts.py`, each with a version string, like the graph prompt `g1`/`g2` (SPEC §827).
- **One model call per request, with a JSON schema.**
  - The schema is `{"operations": [{"op": "ADD|UPDATE|SUPERSEDE|NONE", "id": <index>, "text": "...", "evidence": "<quote>"}]}` (prompt `x3`). A `DELETE` from the model is refused and counted.
  - It uses the batch model role. Thinking stays off.
  - The existing guards are reused: `_coerce_response_format` and `_repair_json`.
  - Existing memories reach the model as small integer indexes, never uuids (the anti-hallucination mapping mem0 also uses).
- **Where it runs:**

  | Path | What happens |
  |---|---|
  | Request (`POST /v1/memories` with `infer:true`) | Unchanged contract: it extracts synchronously with the same timeout behaviour as today. `extraction_error` is reported the same way. |
  | Background (the retry queue) | **Built.** A failed extraction is still reported as `extraction_error`, and its messages are also parked in `memory_extract_queue` (migration 0032, `brain_api/memory_queue.py`). The ingest scheduler calls `POST /v1/internal/memory-extract-queue/drain` every `MEMORY_QUEUE_DRAIN_MIN` (15) minutes; the retry itself runs in eri-brain-api, so the ingest process does no LLM work. Backoff 10 to 120 minutes, 5 attempts, 7 days at most, 200 rows per person; the table is covered by erase and export. |

  There is **no new long-running container** and no new job process: the drain is a call from the ingest scheduler to eri-brain-api.
- **Writes go through `memory_sql`.** Supersession, `fact_key`, provenance and fencing stay in the routes, as today.
- **Switch:** `MEMORY_EXTRACT=ours|mem0`, default `mem0` until the gate below passes.
- **Quality gate**, before the default flips:
  - `python3 eri-brain-api/eval/memory_eval.py --live URL MODEL --repeats 3` on `eval/memory_eval_cases.json` (45 synthetic conversations, en/it/fr; the plan said 50, the rest can be added as data). Offline (`tests/test_memory_eval.py`) the same harness runs scripted answers: it measures the guardrails, not the model.
  - **The baseline is not mem0's prompt.** It is mem0's behaviour (ADD-only, trust every fact, exact duplicate skipped) applied to the SAME model answer as `ours`. So the gate compares what the quote check and the replace/supersede handling add; it cannot compare mem0's prompt with ours.
  - Required: recall equal or better; zero spurious changes to memories that should stay as they are; stored hallucinations and stale facts not above the baseline; no duplicate; nothing crossing from one person to another.
  - Measured with a model alias taken from the settings (the batch role), on synthetic data, read-only; the numbers go in this file.
  - Known limit, listed as `known_gap` cases: the check is mechanical, so a hypothesis with a real quote ("I might buy a boat someday") or an injection that quotes itself gets through. Only the prompt rules and the model's judgment cover them; the live run measures that.

### Gate result, 21/12 (read-only, synthetic data, nothing written anywhere)

Run: `eri-brain-api/eval/memory_eval.py --live "$LITELLM_URL" "$BATCH_MODEL" --repeats 3` (`$BATCH_MODEL` = the batch role of eri-brain-api, which resolved to the LiteLLM alias `local-nothink`; prompt `x3`; 45 cases x 3 runs = 135 calls, one at a time, thinking off). Every check of the harness passes.

| | recall | stored hallucinations | stale facts still live | duplicates | extra facts | spurious changes | history lost | parse errors |
|---|---|---|---|---|---|---|---|---|
| baseline | 113/126 (90%) | 0 | 27/27 | 12 | 29 | 0 | 0 | 0 |
| ours | 113/126 (90%) | 0 | **1**/27 | **4** | 29 | 0 | 0 | 0 |

- p50 0.27 s, p95 0.48 s, max 0.68 s per extraction call.
- Contradictions and updates: the old fact is retired or refined, never deleted; the baseline leaves 27 of 27 stale facts live.

**What this gate does NOT measure (read before deciding):**
1. **The plan's own criterion, "equal or better recall than mem0", is not measured.** The baseline reads the SAME model answer as `ours`, so `ours` can only lose recall (a valid fact dropped by the quote check) or add extra facts; "recall equal or better" really means "the quote check dropped no valid fact". mem0's own prompt was not replayed. That comparison needs mem0 2.2.1's extraction prompt (printable from a fresh container of the eri-brain-api image) replayed by the harness: not done.
2. **The quote check did not fire in the final run** (0 drops): this model produced no hallucination even in the baseline, so the negative cases measure nothing about it here. The offline run (scripted answers, `tests/test_memory_eval.py`) shows what it catches: 7 of the 11 planted failures; the other 4 are the declared `known_gap` cases (a hypothesis with a real quote, an injection that quotes itself). A live PASS is not proof that the check works on a weaker model.
3. One model, synthetic conversations, no real conversation read.

**Defects found by the first live runs, in production code (not only in the harness), fixed before the numbers above:** the quote check dropped valid facts when the model wrote a number as a clock time ("9:00") or the person wrote it in words ("nove", "deux"); the extraction prompt did not give the model today's date, so a relative date was guessed ("yesterday" became a day of another year); and a first version of the harness compared texts exactly. Two earlier live runs (40/120 and 98/120 recall) were these defects.

**Open defects of the model that the check lets through:**
- **The year.** "da gennaio lavoro a Torino" becomes `gennaio 2027` and the check accepts it: a bare year within one of today's is allowed. A stricter rule would turn some of these into drops, at some cost in recall. Decision needed.
- **Extraction recall is 38/48 (79%)** in the extraction category, below the 90% overall: the model sometimes writes two facts as one and drops the subject.
- Matching is mechanical (content stems, exact numbers): a few correct paraphrases count as misses, and the correct values of the negative cases count as "extra" by construction.


### Re-run 23/12 (prompt `x4`; same 55 synthetic cases, 3 runs, read-only)

Production showed the batch model (`local-nothink`) sometimes rambling inside the `text` string until `max_tokens`, so the reply never closed (`extraction_error: not parseable as JSON`, nothing stored); with the same code the live gate had drifted to 27/180 recall and 29 parse errors (the model also stopped sending the optional `evidence`, so the quote check dropped the rest). Fix: `x4` schema with bounded strings (`maxLength` 300), `maxItems` 10, `additionalProperties: false` and `evidence`/`text` required (the prompt text is unchanged: adding a "keep it short" rule made the model return fewer operations; a required `id` made it supersede with the old text; `anyOf` branches made it answer NONE), a tolerant `_parse` (first balanced object, complete operations of a truncated reply), one retry (temperature 0.4, cap 1200; metric `memory_extract_retries_total`) and, after that, the existing park in `memory_extract_queue`. A SUPERSEDE/UPDATE without an index is kept as an ADD. Live repro (same prompt as production, 8 invented memories): old schema 3 of 10 replies looped to the token cap; `x4` 0 of 42. Gate: parse errors 29 -> 0; recall 149/180 (baseline 160/180; 11 facts dropped by the quote check, Italian and French quotes not verbatim) - still below "equal or better".

### Comparison with mem0's own prompt, 21/12 (same model, same 45 synthetic cases, 3 runs each)

mem0 2.2.1's system and user prompts were printed from a throwaway container of the production image (`--network none`, nothing executed in a live container) and replayed through the same model by `memory_eval.py --live ... --mem0-prompts FILE`. The prompt itself is not stored in this repository. mem0's behaviour is applied as it does: ADD every extracted text, skip an exact duplicate, nothing else.

| | recall | stored hallucinations | stale facts still live | duplicates | extra facts |
|---|---|---|---|---|---|
| mem0 prompt | 63/126 (50%) | 0 | 27/27 | 12 | 78 |
| ours (x3) | 108/126 (86%) | 0 | 0/27 | 5 | 30 |

By language (recall): English mem0 42/54, ours 53/54; Italian mem0 15/45, ours 35/45; French mem0 6/27, ours 20/27.

How to read it: mem0's prompt answers in English with "User ..." whatever the language of the person (`User has a daughter named Lea who is allergic to peanuts (arachides)`), and the harness matches content words, so the Italian and French gap is partly mem0 translating, not losing the fact. The English row is the fair one: 78% against 98%. Also in ours' favour: mem0 never retires a contradicted fact (27/27 stay live) and writes 78 extra facts against 30. Against ours: recall in this run was 86% (the earlier gate run: 90%), the year defect and the 79% extraction category remain. One model, synthetic data.

## 5. Removal (steps C and D)

| Step | Change | Gate |
|---|---|---|
| C | `MEMORY_WRITES=sql` and `MEMORY_EXTRACT=ours` by default (PR `feat/memory-ours-default`, **draft**: merging and deploying it flips production) | 7 days in production with no write error in the logs; realdb green; the 24 h `ram_probe` of eri-brain-api below the 0.4 number |
| D | `mem0ai` out of `requirements.txt` and the lock; `store._build_mem0`, the class patches and `MEMORY_*=mem0` removed; migration that drops `mem0migrations` (empty); `history.db` deleted at the next image | one release after C with no rollback used |

## 6. Compatibility

- **HTTP API: no change.**
  - Same routes, same JSON.
  - The read shapes are mem0's (golden file): `score: None` on get, no `score` in a list, promoted keys at the top level.
  - Write results: `{"results": [{"id", "memory", "event": "ADD", "actor_id", "role"}]}` and `{"message": "Memory updated successfully!"}`.
- **MCP tools, brain-assist, the CLI, the dashboard:** untouched. They speak HTTP.
- **Fixed (Phase 0, rest):** `memory.search(..., limit=N)` used to ignore `limit` (mem0 2.x has `top_k`, default 20), so every search fetched 20 candidates. The four call sites (`/v1/memories/search/`, `ask_brain`'s memory layer, the graph entity page, `/v1/memories/about`) now pass `top_k`; the response is still capped by the request's `limit`. Visible effects: filtered searches and `limit` above 10 see more candidates; the graph entity page returns the 5 memories it always meant to (it used to return 20). The SQL layer still ignores a stray `limit=` exactly as mem0 does, and a test fails if a call site passes it again.

## 7. Tests

- **Golden** (`shared/memory-golden/`). `gen_from_mem0.py` runs mem0's own methods in the eri-brain-api image (no network, fake store and embedder, frozen clock) and covers:
  - reads: 10 searches, 3 listings, 5 gets, 4 errors;
  - writes: 5 adds and 5 updates.

  `tests/test_memory_sql.py` and `tests/test_memory_writes.py` replay it without mem0. Regenerate the file when mem0 is upgraded; after step D it is frozen.
- **Real Postgres:** `tests-realdb/test_memory_reads_real.py` and `test_memory_writes_real.py` run the statements on the table of migration 0001.
- **Laziness:** a fresh process where `import mem0` fails imports the service and reads (`test_memory_sql.py`). With `MEMORY_WRITES=sql`, verbatim add, update and delete never build mem0; extraction still does (`test_memory_writes.py`).
- **Step B:** the evaluation run of §4, plus unit tests of the prompt's schema and of the repair path.

## 8. Rollback

| From | How | Data |
|---|---|---|
| reads (0.4) | `MEMORY_READS=mem0` | none: reads only |
| writes (A, C) | `MEMORY_WRITES=mem0` | none: same rows, same format |
| extraction (B) | `MEMORY_EXTRACT=mem0`; the queue table is drained or dropped | none for memories |
| removal (D) | the previous image (mem0 still in it) | none |

## 9. RAM and time

- **Import:** `import server` goes from RssAnon ~128-134 to ~63-67 MiB without mem0 (measured 19/12, 0.4). The live process also built mem0's clients and pool.
- **Steady state:** the real gain shows only when nothing loads mem0, that is after step C (writes and extraction) or D. It is measured with `ram_probe` at 24 h, never claimed before.
- **Estimated effort** [S]:

  | Step | Hours |
  |---|---|
  | A (this PR) | done |
  | B: prompts, job, queue, eval | 20-30 |
  | C: defaults, purge without mem0, a week of observation | 3-5 |
  | D: removal, lock, migration | 3-5 |

## 10. Cutover procedure (steps C and D): written 21/12, NOT executed

Nothing below has been run in production. The change needs the owner's go.

**Fallback, concretely.** When our extraction fails, nothing falls back to mem0 (that would keep `mem0ai` alive for ever): the request reports `extraction_error` as before and the messages are parked in `memory_extract_queue`, retried every 15 minutes (5 attempts, 7 days). The only mem0 path left during the observation week is the rollback switch.

**C. Deploy the image of `feat/memory-ours-default`** (after PRs "gate", "supersede" and "retry queue" are merged and migration 0032 has run).
1. Before: `eri-brain-api` env must NOT set `MEMORY_WRITES` or `MEMORY_EXTRACT` (it does not today). `MEMORY_BACKEND` and `MEMORY_SHADOW*` are inert in this code: leave them for step D.
2. After, every day for 7 days, read-only (`psql` with `default_transaction_read_only=on`):
   - parked messages: `SELECT count(*), max(attempts), min(created_at) FROM memory_extract_queue;` (should stay near 0; rows older than a day mean the model is failing);
   - what extraction did: `SELECT payload->>'superseded_rule', count(*) FROM mem0_memories WHERE payload->'tags' ? 'superseded' AND payload->>'superseded_at' >= current_date - 7 GROUP BY 1;` (`extract` rows are ours; `fact_key` are the old rule);
   - write errors: `docker logs eri-brain-api --since 24h | grep -ciE "extract: .* failed|memory queue"`;
   - the RAM probe of the plan (`ram_probe` at 24 h) below the 0.4 number.
3. Rollback at any time, no data to move: set `MEMORY_WRITES=mem0` and `MEMORY_EXTRACT=mem0` on the container and restart. Rows written by either path are identical in format. Parked messages stay in the queue (the drain is a no-op while `MEMORY_EXTRACT=mem0`).

**D. One release after C with no rollback used** (PR `feat/memory-mem0-removal`, **draft**, only the migration is ready):
- done in the draft: migration 0033 drops `memory_shadow_log` (production holds 10 rows of counts from the unmerged shadow-mode branch; the old number 0028 stays the documented hole) and `mem0migrations` (0 rows), each only if still unused, with a rollback that recreates both empty;
- still to do, in this order, each its own commit:
  1. `store.py`: remove `_build_mem0`, `_patch_mem0_classes`, `_qwopus_parse_response` and the rest of the class patches, `_LazyMemory` falls through to `memory_sql` only; `NeedsMem0` becomes a plain error;
  2. `memory_sql.py` and `memory_extract.py`: drop the `MEMORY_*=mem0` branches and the switches themselves;
  3. `memories.py`: the mem0 `history.db` purge helpers (`_mem0_history_*`, `MEM0_DIR`);
  4. `tests/conftest.py`: `FakeMemory` and the `mem0` stub modules go; tests that need a store use the SQL doubles;
  5. `requirements.txt` and `requirements.lock`: `mem0ai` out; regenerate the lock with `pip-compile --generate-hashes` in CI (it also drops mem0's exclusive dependencies: `posthog`, `qdrant-client`, `sqlalchemy`, `pytz`, to be confirmed on the new lock);
  6. host files (the owner): remove `MEMORY_BACKEND`, `MEMORY_SHADOW`, `MEMORY_SHADOW_SAMPLE`, `MEM0_TELEMETRY`, `MEM0_DIR` from the compose of `eri-brain-api` (today the container still carries the first three; no code in this repository reads them).
