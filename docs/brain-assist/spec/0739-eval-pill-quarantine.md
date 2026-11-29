## 739. Eval: voice set without reasoning, quarantined cases, the chronic reds (2026-11-29, branch `feat/eval-pill`)

**Why.** The `pill` set ran with the person's reasoning on while the voice never reasons in production (0 of 128 turns), and four cases had been red since their first run, falsifying every reading.

### 739.1 Contract

- A set may carry `thinking` / `reasoning_level` (a case overrides it, else the person's preference as before). `pill.json` is `thinking: false`. The run's `config.thinking` records what was used.
- `quarantine: "<reason>"` on a case (a sentence, a bare flag is refused): the case still runs and is shown (`QRT`), but is out of `totals.ok/n` and the categories, never a regression in `compare`; `totals.quarantined` lists it. `rescore` applies a quarantine added or lifted since the run.
- The four chronic reds, read against the saved runs:
  - `core/light-off-is-a-write`: wrong expectation. The live light was already off, the model read the state and said so (same two right ways as `pill/light-off`: `any_of`). Fixed.
  - `places/neg-carbonara`: wrong expectation. A recipe is the chef agent's job (`consult_agent`); the case now forbids the place tools and checks for a real recipe. Fixed.
  - `pill/call`: behaviour. For «Chiama Bob.» the model calls `calendar_events`, never `call`, in 4 of 4 runs (thinking on). Quarantined with that reason; to open as a bug and re-check with `thinking: false`.
  - `default/mutuo-assicurazione`: lives in the owner's private set (`EVAL_DIR/cases/default.json`), not in the repository, so it is NOT touched here. Nine of nine runs fail both numbers with different wrong values each time (retrieval or an outdated expected total: undecided without reading the document). Quarantine it there with `quarantine`, or fix the number.

### 739.2 Tests and what is verified

`tests/test_eval_quarantine.py`: validation, score and compare, set-level `thinking` reaching `start_turn`, the shipped sets, the corrected expectations. NOT verified: any of these cases against a model (no free GPU); `pill/call` with `thinking: false` is unknown.
