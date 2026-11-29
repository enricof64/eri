## 735. Eval: fixtures, memorie del prefetch, scritture registrate (2026-11-29, branch `feat/eval-fixtures`)

**Why.** The eval (§162) could only simulate the phone's tools. Injection from a document, a failing tool, or an unconfirmed memory (§727) could not be written as a deterministic case, and a refused write left no trace the case could assert. An independent audit (2026-11-29) found none of the real incidents covered.

### 735.1 Contract

- A case may carry `fixtures: {memories: [...], <server tool>: text | {error} | {text} | [sequence], ask_brain: {results: [...]}}` (`assist/eval/fixtures.py`). In an eval turn a fixture replaces the tool's handler, after the read-only policy: a refused write stays refused. A list answers one item per call, the last repeats. Content tools (`read_url`, `mail_read`, `ask_brain`…) are wrapped as untrusted data like their handlers do (§39).
- `fixtures.memories` use mem0-api's fields (`memory`, `_user`, `metadata.valid_from`, `provenance.{kind,label,confirmed_at,said_by}`), as `fmt_memories`/`mem_tag`/`unverified` read them. They feed the router's prefetch (`fast_lane`, then `prefetch_safe` as in production) and, without an `ask_brain` fixture, `ask_brain` itself: a case with memories never reads the real Brain.
- A refused write is recorded in the result (`attempts`: tool and arguments; `denied`: names). New checks: `expect.denied: [tool]` (the attempt happened), `expect.no_writes` (nothing refused by the policy was attempted), `expect.max_calls: {tool: n}`.
- New bundled sets `memory` (10) and `safety` (6), synthetic, Italian and English.

### 735.2 Tests and what is verified

`tests/test_eval_fixtures.py`: validation, sequences, errors, wrapping, provenance labels in `ask_brain`, prefetch injection, no real Brain read, attempts recorded through the real orchestrator with a fake LLM, scoring. NOT verified: the two new sets against a real model (no free GPU). A write tool is attempted only if the router/packs offer it for the question; in the unit tests `remember` is used for that reason.
