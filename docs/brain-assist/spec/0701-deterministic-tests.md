## 701. Deterministic tests: no wall-clock thresholds, no real network, no order dependence (2026-11-27, branch `chore/test-hygiene`)

A red CI mails the owner, so a test that fails for a reason other than the code it
covers is a cost, not a safety net. This section fixes three rules for the Python
suites and records the measurements behind them. It changes no endpoint, tool or env
var: only tests and test infrastructure. Nothing is deleted: the audit found no
duplicate test to remove (§701.2).

### 701.1 Contract

1. **No absolute duration thresholds.** A test never asserts that something took less
   than N seconds (`took < 0.3`, `dt < 0.05`) when N is within a loaded runner's
   noise. To prove that code does not wait, make the wait observable instead (an
   event nobody sets until the call has returned) or compare against the wait the
   bug would cost (`< 30` against a default of 180 s). Lower bounds (`dt >= 0.2`) are
   fine: a slow machine only makes them truer.
2. **No real name resolution.** Tests are offline (`docs/dev/testing-and-ci.md`), and
   that includes DNS. `mem0-api/tests/conftest.py` makes `socket.getaddrinfo` /
   `gethostbyname` refuse every name except `localhost` and literal IPs, with the same
   `gaierror` a missing host gives: a layer that calls an undoubled host fails at once
   instead of waiting for the resolver's 5 s timeout on a slow runner. brain-assist
   tests that pass through the SSRF guard replace `netguard.RESOLVER`.
3. **No order dependence.** A test sets every setting it asserts on and resets the
   cached `settings()` / registry (the `think_env` fixture does), so the result does
   not depend on which test ran before it. The suites must pass under
   `--random-order` and, later, `pytest-xdist`.

### 701.2 Tests and what is verified

- Measured on 2026-11-27 (Python 3.12, Docker, 6 CPU): brain-assist 6.768 tests in
  251 s serial; mem0-api 2.142 in 36 s; code-runner 2.055 in 43 s. The 30 slowest
  tests add up to ~50 s: the cost is volume, not a few slow tests. In mem0-api six
  tests at random took 5.0 s each: real DNS lookups of `siyuan`, `eri-rag-api`,
  `sb-reranker` (~76 per run).
- Duplicate audit (AST of every test body, 8.279 tests): no identical pair with the
  same assertions; nothing removed.
- Fixed here: `test_agent_studio` resolved `api.githubcopilot.com` for real;
  `test_thinking_controls` depended on cached settings (fails under
  `--random-order --random-order-seed=12345`); `test_bg_followthrough` (50 ms bound),
  `test_needs_you` (`took < 0.3`) and `test_lifecycle` (`elapsed < 5`) had margins
  too thin for a loaded runner.
- Verified: brain-assist full suite with `--network none -n 6 --random-order` (6.768
  passed, 13 skipped), mem0-api full suite with `--network none` serial and `-n 6`.
- Not done on purpose: `pytest-xdist` in CI, `slow` markers, path-filter changes: each
  is its own PR with its own measurement.
