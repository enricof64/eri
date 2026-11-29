## 733. Summaries without copies, and «is this still true?» (2026-11-29, branch `feat/mem-doc-summaries`)

**Why.** The weekly hierarchy (`scripts/hierarchy.py`) copied the false facts into its summaries and lost their provenance; it read
`GET /v1/memories/?limit=3000`, which mem0 truncates BEFORE the superseded/archived filter, so on ~6,800 rows it never saw its own
summaries and created a new one every week (measured read-only on 2026-11-29: 167 live L2 summaries for 16 categories, 12 live L3). And a
fact with no `fact_key` is never replaced by a newer value, so nothing ever asks whether it is still true. Block B4 of
`docs/design/2026-11-29-memories-from-documents.md`.

### 733.1 Contract

- `GET /v1/memories/hierarchy` (live L2/L3 rows of a scope, SQL, no page limit) and `GET /v1/memories/summary-input`: the live memories a summary may use, the
  tag and state filters applied IN SQL. Left out, with counts: a conflict, an empty row, and an UNCONFIRMED DOCUMENT fact of category preference, health, identity or
  relationship (those are proposals now; a summary must not launder them). `mem0api/lifecycle.py`, registered before `memories`.
- `POST /v1/memories/hierarchy` replaces instead of copying: the newest live summary of (scope, level, category) is rewritten in place with
  `provenance = {kind: scenario, via: hierarchy, derived_from: {total, by_kind, confirmed, weakest, left_out, source_ids <= 50}}`; none exists -> created.
  `cleanup=true` also retires the older copies (soft: tag `superseded` + `superseded_by`; nothing deleted), `dry_run=true` returns the plan only.
- `scripts/hierarchy.py` uses them. `--plan` prints COUNTS only (usable inputs by kind, what was left out, existing copies, what would be created / updated / retired), no model
  call, no write. `DRY_RUN=1` prints the plan and the text. `HIERARCHY_CLEANUP=1` (off by default) retires old copies: the weekly cron therefore starts replacing
  in place but never retires anything by itself. The first cron run after deploy REWRITES the newest copy of each summary (that is the point); the ~150 older copies stay until
  the owner runs the cleanup.
- «Is this still true?»: `last_evidence_at` = the newest of a person's confirmation, a stored `last_evidence_at`, `valid_from`, creation. A live fact with NO `fact_key`, of a category
  with an age (preference 365 days, relationship 730, health 540, finance 395, commitment 395, work 540, personal 540, asset 730), older than that and not snoozed, is a card.
  `GET /v1/memories/stale` returns them oldest first, `MEMORY_STILL_TRUE_DAILY` (default 1) a day (answers count; `all=true` lifts it). `POST /v1/memories/{id}/still-true`
  `{answer: yes|no|later}`: yes = a person's confirmation (`confirmed_at`, `last_evidence_at`), no = retired like «Vecchio» (soft), later = asked again in 30 days.
  Scenario, derived and unknown-source rows never. No retrieval weight changes (decision for the owner). Dashboard: «Memorie → È ancora vero?» (one card a day).
- NOT built: re-evidence from a newer document for a fact with no key (needs a semantic match; today only a person's «yes» refreshes it).

### 733.2 Tests and what is verified

- `mem0-api/tests/test_memory_lifecycle.py` (8): the hierarchy list is SQL without LIMIT and skips retired copies; summary input leaves out unconfirmed document preferences and conflicts and counts them;
  dry-run plans without writing; upsert rewrites in place with provenance (source ids cut to 50) and retires copies only on request; creation when none; staleness rules (confirmation, restatement, fact_key,
  snooze); daily budget and `all`; the three answers, no DELETE, other people refused.
- `tests/test_hierarchy_summaries.py` (4) and the existing nightly-spaces tests (a work space's summaries still go through its own space): provenance counts and weakest kind, one replace call and no old list read,
  dry-run, a plan with counts only and no model call. Dashboard model test, whole suite 1,344 pass, lint clean.
- Read-only on the real corpus (SQL, counts): 167 live L2 copies in 16 categories (about 151 would be retired by a cleanup), 12 live L3, 2,928 usable memories, 322 unconfirmed document facts of a sensitive
  category that a summary would now leave out, ~794 facts that are past their category age with no key (finance 273, asset 203, commitment 179, relationship 63, health 52, preference 23).
- NOT done on purpose: no summary regenerated or retired on real data, no memory touched. Not verified against a live mem0-api (these endpoints are new).
