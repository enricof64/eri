## 732. Review queue for proposals, budget and nodistill (2026-11-29, branch `feat/mem-doc-nodistill`)

**Why.** §731 puts what needs a person into `memory_proposals`; a table nobody reads is a silent loss. This block gives it a place in the
«Memorie» tab with a small daily budget, and adds `nodistill`: a way to keep a folder out of the distiller WITHOUT removing it from the search
(`nobrain` removes it from both). Block B3 of `docs/design/2026-11-29-memories-from-documents.md`.

### 732.1 Contract

- `GET /v1/memory-proposals/queue?user_id=&all=`: pending proposals grouped by document, oldest first, at most `MEMORY_PROPOSAL_DAILY_DOCS` (default 5) documents a day:
  documents already decided today (`confirmed`/`rejected` by a person, not by expiry) count against the budget; `all=true` lifts it on request. Answers
  `{budget: {daily, decided_today, remaining}, pending: {documents, proposals}, documents: [{doc_id, title, source, classification, proposals}]}`.
  A proposal without a document is its own card. Confirm per document is §731's `POST /confirm-doc`; expiry (60 days) happens on read, never admits anything.
- Dashboard «Memorie → Proposte da documenti» (`js/tabs/memorie.js`, pure model in `memory-proposals-model.js`, it/en strings): per document, each fact with who it is about, why it waits
  and the quote; «Giusto, ricorda» / «No» per fact, «Tutto giusto per questo documento» / «Scarta tutto» per document, «Mostrane altri» when the daily budget hides more. A confirmed
  fact reloads the memories. No change to the existing «Da rivedere». The Android apps have no hook for it yet (they read the same API).
- **`nodistill`** (`ingest_core/files.py`, `distill.py`, sources): the Nextcloud system tag `nodistill` on a folder (covers its subtree) or a file, the Paperless tag `nodistill`, and
  `DISTILL_EXCLUDE_PATHS` (substrings of the Nextcloud path). Such a document is indexed as usual and never queued; a candidate queued earlier under an excluded PATH is completed unread
  (`classification.source = nodistill`). `nobrain` is unchanged (it prunes the walk). Operator guide: `docs/operate/memories-from-documents.md` (+ `.it.md`).
- Not changed: no memory is removed or archived by `nodistill`; a tag added later does not close an already queued candidate (only a path does).

### 732.2 Tests and what is verified

- `mem0-api/tests/test_memory_proposals.py`: the queue groups by document, respects the budget and `all=true`.
- `mem0-dashboard/tests/memory-proposals.test.mjs` (model) and the whole dashboard suite (1,333 pass), `i18n-lint` and `ui-lint` clean.
- `mem0-ingest/test_nodistill.py` (5): the tag is read and is not the `nobrain` tag, a tagged folder covers its subtree and not a same-prefix sibling, path matching only for Nextcloud,
  enqueue never calls the queue for an excluded path, a candidate queued before the path was added is closed without a model or memory call.
- NOT verified: the dashboard in a browser against a live API (no real proposals exist yet), the Nextcloud tag on a live server.
