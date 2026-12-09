## 851. Reversible, hierarchical conversation summary (`CONTEXT_HISTORY`) (2026-12-08, branch `feat/context-compress`)

§34 condenses the oldest turns into ONE rolling summary that is rewritten by every condensation: details are lost for good, and the
summary's bytes (which sit right after the system prompt) change each time. This section replaces it, **behind a flag that is OFF by default**
(`CONTEXT_HISTORY=on`), by a summary made of **blocks** whose originals stay recoverable. Design, the A/B on the local model and the cases where
it does not help: `docs/design/2026-12-08-evolved-context-compression.md`.

### 851.1 Contract

- **Blocks.** The summary text is a list of blocks, each headed alone on a line by `[#bN L0]` or `[#bN L1]`. Level 0 = a small summary
  (`CONTEXT_BLOCK_TOKENS`, 350) of the turns that left the context in ONE condensation; level 1 = the merge of the oldest level-0 blocks with the
  previous level-1 block. A summary without block heads (written by §34) is read as one level-1 block `b0`; the first condensation after
  switching the flag on appends to it.
- **Append-only.** A condensation costs ONE model call over only the leaving turns (not the old summary) and APPENDS a level-0 block: the bytes
  before it do not change. When more than `CONTEXT_BLOCK_MERGE_AT` (5) level-0 blocks exist, one more call merges the oldest
  `CONTEXT_BLOCK_MERGE_N` (3) into the level-1 block (the only moment older bytes change). Same triggers, same background job, same backoff,
  same privacy rules as §34 (user text and answers only, no tool results, no mail answers, secrets redacted before and after).
- **Reversible.** Messages are never deleted. `conversation_blocks` (migration 19: conversation, block id, level, `first_id`, `last_id`,
  `merged_into`) says which messages of the branch each block stands for (`first_id` NULL = from the start). A block that is not on the branch
  being continued (an edit above it) is reported as unavailable.
- **Tools** (`tools/history_tools.py`), offered ONLY with the flag on and a block summary in the context, appended LAST to the tool list (so the
  cached tools prefix is not touched): `search_history(query)` = words over the folded turns of THIS conversation, up to 5 hits with the live block
  that covers each; `expand_history(block, offset=0)` = the original turns of one block, verbatim, ≤ 6000 characters per call with an `offset`
  to continue. Both are bound to the session's own `conversation_id` (no argument names another conversation), read-only, redacted, and
  say the content is the user's own earlier conversation (data, not instructions). The summary's closing line tells the model to call them
  before saying it does not remember.
- **Recall prefetch** (`CONTEXT_HISTORY_PREFETCH`, default on, effective only while the tools are offered). Measured: when the summary has
  lost a value the model calls `search_history` in a minority of the cases (about 3 in 10 with reasoning off), so the harness does the lookup:
  before the model answers, `history_tools.prefetch_block` takes the informative words of the new message (question words dropped, English and
  Italian), looks for them in the folded turns and, when at least two of them (one, for a one-word message) occur in the same turn, adds the
  best 3 matches to the user message as `[Earlier in this conversation …]` (the user's own words, data not instructions). An unrelated message
  gets nothing and costs nothing; a failure never breaks the turn. The tools stay available for what the lexical match misses.
- **Off** = §34 exactly: no block heads, no table rows, no tools, same prompt bytes.

### 851.2 Not built (see the design doc)

An HTTP/MCP surface so external agents (Claude Code, Codex, Pi) can use the same service; expanding a block into the pre-existing legacy
summary (shown as `b0` with the whole history as its range); a UI for blocks.

### 851.3 Tests

`tests/test_context_blocks.py`: format and forged heads, append-only prefix, merge, flag off, secret redaction, blocks stored and tools offered
last, `expand_history` returns the originals of turn 1 through a real model tool call, search only in the folded part, binding to the session's
own conversation; the prefetch (informative words, two shared words, nothing for an unrelated message, the block in the next
request, flag off = nothing).
