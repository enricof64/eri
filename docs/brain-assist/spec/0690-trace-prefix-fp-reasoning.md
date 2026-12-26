## 690. Trace keeps the prefix fingerprint and the reasoning level (2026-11-27, branch `feat/trace-prefix-fp`)

Audit of 2026-11-27, item 2: `prefix_fp` was computed on every LLM step and thrown
away, so «we changed the prefix» could not be told from «llama.cpp evicted the
slot» when a turn started with a cold cache (54% of chat turns had under 50%
cached). The step rows of `meta.trace.llm_steps` now keep it, with the level of
reasoning. Not done: any change to the cache itself, or to `livebus`.

### 690.1 Contract

- Each row of `meta.trace.llm_steps` gets two OPTIONAL fields:
  `prefix_fp` (`tools:<6 hex> sys:<6 hex> hist:<6 hex>`: truncated SHA-1 of the tool
  schemas, the system prompt and the history before the user message; at most 60
  characters) and `reasoning` (`off`, `on`, or the effort word sent, e.g. `low`,
  `high`, `xhigh`; at most 20 characters).
- No personal data: hashes and a level word. Rows recorded before, or without the
  field, read exactly as before (every reader uses `.get`); no migration.
- `reasoning` is computed per step (`_reasoning_label` in `orchestration/loop.py`), so a
  turn that switches reasoning off (PR old PR 751, when merged) shows it.
- Reading it: two consecutive turns of one conversation with the same `tools:` and
  `sys:` but a low `cached_tokens` point to eviction; a different `tools:`/`sys:`
  points to a prefix change on our side; `hist:` always grows.

### 690.2 Tests and what is verified

`tests/test_tool_packs_p0.py`: capture keeps and truncates the fields and an old row
has neither; a recorded turn has the hash shape and `reasoning`; label from kwargs.
The existing exact-row test now includes `prefix_fp`. NOT verified: use on real data.
