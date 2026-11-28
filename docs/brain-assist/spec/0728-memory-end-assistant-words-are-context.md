## 728. End-of-conversation memory: assistant words are context, never a source (2026-11-28, branch `fix/memory-end-assistant-loop`)

**Why.** After §727 the voice said «I know you prefer not to wear shoes» (a wrong memory), the user questioned it, the assistant said «it was my mistake», and the end-of-conversation extraction then wrote a NEW `personal` memory «prefers going barefoot» from the assistant's own sentence: assistant asserts, summary stores it as a fact about the person. Builds on §163 (numbers only the assistant wrote), §166 (provenance), §727. Not done on purpose: no change to the journal summary beyond the prompt rule, no edit/delete tool.

### 728.1 Contract

- `memory_end.PROMPT`: assistant lines are CONTEXT ONLY; a fact about the person needs the person's own words; a preference needs a first-person sentence; a question or doubt is not a statement; contested claims save nothing; every fact carries `evidence` (exact words of the person).
- Code guard (`grounding`), independent of the model: `evidence` given but not found in a sentence of a USER message, or found in a question (`?`, «in che senso…», «perché…») -> fact discarded (`facts_unverified`). A preference/absolute fact (prefers, likes, hates, never, always, only; IT/EN/FR) needs evidence that is a first-person preference sentence, else discarded. A non-preference fact without `evidence` is still written as before, unconfirmed.
- Provenance (`fact_payload`): a fact backed by user evidence is written `{kind: stated, via: conversation-end, said_by: person}`; anything else keeps `{kind: conversation, said_by: null}` (waits in «Da rivedere», not injected as a preference by §727).
- `mem0api/graph.py`: the legacy graph and `_build_graph` skip memories tagged `superseded` / `archived`; the rebuild deletes their `mem_graph_cache` rows, so no orphan entities and the Brain View resolver stops naming them. A restored memory is re-extracted.

### 728.2 Tests and what is verified

`brain-assist/tests/test_memory_end.py` (assistant claim contested -> nothing; «io odio il coriandolo» -> stated by the person; assistant summary not confirmed -> no preference; plain fact without evidence stays unconfirmed), `mem0-api/tests/test_graph_retired.py`. Fake LLM only. Not verified: no real model was run, so how well it fills `evidence` is untested; a model that omits it just loses preference facts (conservative), and the cache cleanup was checked on SQL strings, not a real Postgres.
