## 693. Fast-lane memories go in a data block (2026-11-27, branch `fix/wrap-fast-lane-memories`)

Audit of 2026-11-27, item 4. The fast lane (`fast_lane`, before the first LLM
step) puts the person's most relevant memories at the head of the user message as
«[From the Brain, most relevant memories ...]». That text was plain, while the same
memories coming from `ask_brain` are wrapped by `wrap_untrusted` (SPEC §39). A
memory written while a hostile content was in the turn would come back, in every
future turn, as text of ours. Not done: the persona summary in the system prompt
(`What you already know...`) is a different path and is NOT touched here.

### 693.1 Contract

- The list of memories is one `<dati_esterni source="ERI Brain (memories)">...</dati_esterni>`
  block (neutralised, a hostile closing tag cannot end it). Our own sentence («may be
  incomplete or outdated; a document wins ...») stays outside the block, and the
  whole thing keeps its square brackets.
- It lives in the user message only: the system prompt and the tool schemas, which
  carry the prompt cache, are unchanged (the byte-for-byte prefix tests stay green).
- Empty memories: no block at all, as before.

### 693.2 Tests and what is verified

`tests/test_fastlane_memories_untrusted.py`: the block is present, wrapped, our note
outside, a memory containing the closing tag cannot close it, and the system message
holds no data block. NOT verified: model behaviour with the new framing.
