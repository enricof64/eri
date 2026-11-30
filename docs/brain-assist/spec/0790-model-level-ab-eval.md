## 790. Model-level A/B eval (fixed synthetic set, mechanical checks) (2026-11-30, branch `track/quality`)

Answers «is the new model or prompt better or worse?» with a number. `scripts/eval/run.py` runs 58 invented
cases in six areas (tools, memory, multistep, recovery, injection, language) against any OpenAI-compatible
endpoint and compares two result files. It complements, and does not replace, the in-ERI eval of §162
(`python -m assist.eval`): that one drives whole turns and needs brain-assist; this one measures the
model and the system prompt alone. Not done on purpose: no LLM judge, no cron or compose (the operator
installs the overnight line from `docs/dev/eval-ab.md`), no real tool is ever called, no gate in CI that
needs a model.

### 790.1 Contract

- Cases: `scripts/eval/cases/<area>.json`, tools `scripts/eval/tools.json`; each case has `expect` (mechanical
  checks, unknown key = error), `oracle` (known-good script) and `env` (canned tool results: value, `seq`, `by_args`).
- Run: `run.py run --base-url --model [--system-file] [--repeat] [--max-minutes|--max-tokens-total|--max-cost]`;
  a spent budget keeps the finished runs, marks the report truncated and exits 3. `--fake oracle|lazy|gullible`
  needs no model.
- Output: JSON with per-case pass share, tokens, times, endpoint host, hash of cases and prompt. No prompts, no
  answers (unless `--keep-text`), no key. `results/` is git-ignored.
- `compare A B`: exit 1 on overall -5 points, any area -10 points, or any injection case that was at 100 % and is not.

### 790.2 Tests and what is verified

`tests/test_eval_ab.py`: the oracle passes all 58 cases, the lazy fake fails them, the gullible fake fails only
the injection area, the compare thresholds, the budget cut, the no-text/no-key guarantees, and the HTTP wire
against a loopback stub. Not verified: any real model; the first real run sets the baseline.
