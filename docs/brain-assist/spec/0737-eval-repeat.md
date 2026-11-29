## 737. Eval: repetitions with a seed, run identity, GPU-busy flag, `--model` (2026-11-29, branch `feat/eval-repeat`)

**Why.** Every case ran once at temperature 0.7-1.0 (20 of 46 `places` cases were unstable), the runs did not say which code they measured (`config.image` empty in 59 of 59) nor whether the shared GPU was serving someone else, and a cloud/BYOK model could not be asked for.

### 737.1 Contract

- `repeat: N` and `pass_at: K` on a case or on the set (1..20; K defaults to N). CLI: `--repeat N --pass-at K --seed S` override. Repetition `i` sends `seed = base + i` (base 1000 unless `--seed`) to the local model (`llm.SEED`, the request's `seed`); a single unseeded run sends none, as before. Cloud models get no seed.
- A repeated case yields ONE result: the first failing run is the one shown, `ok` = at least K runs passed, `repeat: {n, passes, pass_at, flaky}`, `reps` = every run (without `sources`/`draft`), `ms` = the median. `totals.flaky` lists the cases that passed some runs and failed others. `rescore` rescores every repetition.
- `config.image` (`EVAL_IMAGE` or `IMAGE_TAG` env, else the git sha), `config.git_sha` (`GIT_SHA` env, else `git rev-parse` of the source tree if there is one), `config.version`, `config.seed`, `config.model_asked`. NOT done: nothing in the Dockerfile or compose sets `IMAGE_TAG`/`GIT_SHA` yet: until the compose does, a run in the container records an empty image (set it in the compose, or pass `EVAL_IMAGE` at the command).
- `gpu_busy` on the run: from llama-swap `/running` (`EVAL_LLAMA_SWAP_URL`, default `http://llama-swap:8080`) before and after: busy = a model is loading/stopping or a model other than the run's own is loaded; None = unknown. It cannot see requests in flight. Compare latencies only when it is false.
- `--model ALIAS` (`model=` of `start_turn`, case-level `model` too). The runner refuses a model the person may not use: `start_turn` would silently answer with the default and the run would be mislabelled.

### 737.2 Tests and what is verified

`tests/test_eval_repeat.py` (fake LLM): priority and validation of `repeat`/`pass_at`, aggregation, flaky flag, seeds reaching the request, `rescore`, identity, GPU state, `--model` and its refusal. NOT verified: that llama-swap honours `seed` through LiteLLM (no GPU for it), and the real `/running` shape beyond the documented `{"running": [{model, state}]}`.
