## 727. Unconfirmed memories are not facts about the person (2026-11-28, branch `fix/memory-source-label`)

**Why.** A voice turn said «I know you prefer not to wear shoes». The memory was distilled from a document (the options of a quiz, read as preferences). Prefetch injected it labelled «from document X» at full weight, no rule forbade stating it as certain, and when the user questioned it the assistant answered «it was my mistake», denying a memory that existed. Builds on §166 (provenance) and §163 (a document wins). Not done on purpose: no tool lets ERI edit or delete memories by itself.

### 727.1 Contract

- `mem0api/provenance.py`: a `document` memory nobody confirmed weighs 0.85 (below stated 1.05, confirmed 1.12 and a chat fact said by the person 1.0); its label ends with `, not confirmed`.
- `brain_tools.mem_tag` (used by `fmt_memories`, i.e. the prefetch block, and by `ask_brain` lines): a memory that is document / chat-not-by-the-person / imported / derived / unknown, without `confirmed_at`, always carries «not confirmed»; if its text is a preference or an absolute/exclusive claim (prefers, likes, hates, never, always, only; IT/FR equivalents) it also carries «unverified, do not assert». Confirmed and `stated` memories are untouched.
- Prompt (`RULES`) and prefetch/`MEMORY_NOTE` wording: never say «I know that you prefer…» for an unconfirmed or document-sourced fact; either skip it or name the source and ask; if the user questions a stated fact, answer with its source, never call it «my mistake» when it came from a stored memory; ERI has no memory edit/delete tool, so it offers the correction and points to the Memories section (confirm, correct, delete).
- Prefetch (`prefetch_safe`): an unconfirmed preference/absolute from a document, chat or L2/L3 synthesis is NOT injected unasked (lower weight only reorders); `ask_brain` still returns it tagged. Prefetch header reworded: a document wins on its own numbers/dates/clauses, never on facts or preferences of the person. L2/L3 summaries (`hierarchy.py`) still lose provenance: untouched here, filtered only at prefetch when `kind: scenario` and unconfirmed. `confirmed_at` stays a human act, no backfill. ERI has no confirm/outdated/archive tool: it cites the line and passage and points to the Memories section.

### 727.2 Tests and what is verified

`brain-assist/tests/test_memory_provenance.py` (format, marker, confirmed/stated untouched, `ask_brain` lines, prompt rules, follow-up context keeps the source), `mem0-api/tests/test_memory_provenance.py` (weight order, label). Synthetic quiz case only. Not verified: no real model was run, so the effect on the wording of real answers is untested; the live eval sets need a model and were not extended.
