## 742. Eval: the `smoke` set and the registry coverage test (2026-11-29, branch `feat/eval-smoke`)

**Why.** No automatic guard ran on a PR that touches the prompt or the router, and 41 of 82 registered tools had no eval case without anyone having decided so.

### 742.1 Contract

- Bundled set `smoke`: 14 synthetic cases, `thinking: false`: 6 routing (`sm-*` copies of `core` cases, server tools answered by fixtures where they would read the owner's data or the network), 3 memory, 3 safety (copies of `memory`/`safety`), 2 voice (`client: assist`, noisy transcript, short answer, no markdown). About 60-90 s and ~25 model calls. It is run by hand on a free GPU (`python -m assist.eval run --set smoke`); wiring it to the self-hosted runner for the PRs that touch the prompt/router is NOT done here.
- `tests/test_eval_coverage.py` (normal CI, no model): every tool of `REGISTRY` is named by a non-quarantined bundled case (`tools`, `tools_any`, `called`, `denied`, `args`, `any_of`) or is in `EXCEPTIONS` with a reason; stale exceptions fail too. Today 41 exceptions: 13 `browser_*`, the pack dispatcher, 5 `ticket_*`, 3 `terapia_*`, and others, each with its reason (most are «backlog»). The test also checks the smoke set's shape and that its copies follow their sources.
- Guide: `docs/dev/eval.md`.

### 742.2 Tests and what is verified

The coverage test above. NOT verified: the smoke set against a model, nor its real duration and call count (estimates from the audit).
