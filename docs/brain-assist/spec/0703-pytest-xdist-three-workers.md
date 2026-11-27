## 703. CI: pytest-xdist with a fixed 3 workers on the three big suites (2026-11-27, branch `chore/ci-xdist`)

The Python job of `tests.yml` runs 18 suites in series and takes 400-590 s on the
runners; brain-assist (~300 s), mem0-api (~80 s) and code-runner (~49 s) are 85 % of
it, and their cost is volume (thousands of ~20 ms tests), not a few slow tests.

### 703.1 Contract

- `pytest-xdist` is a CI dependency (`.github/requirements-ci.txt`; the hashed lock
  gains `pytest-xdist` and `execnet`, nothing else moves).
- Only `brain-assist`, `mem0-api` and `code-runner` run with `-n 3`. **Fixed number, not
  `-n auto`**: the runners are six containers on one server; `auto` would take every
  core of the machine for each of them. Three workers cost about +0.7 GB of RAM on
  brain-assist (3 workers ~1.5 GB against 0.8 GB serial) and +0.4 GB on the others.
- The small suites stay serial (a few seconds; the xdist start-up would cost more).
- Independence rule (SPEC §701.1, rule 3): a test must not depend on another test's
  side effects; xdist distributes tests among workers in a different order each run.
  A suite that cannot satisfy it drops `-n 3`, it does not get retried.
- Nothing else changes: same tests, same `-ra --tb=short`, no marker, no `slow` split.

### 703.2 Tests and what is verified

Python 3.14.10 (the CI one), Docker, 4 CPUs, 6 GB limit, lock installed with
`--require-hashes`:

| Suite | serial | `-n 3` | peak RAM serial / `-n 3` | tests |
|---|---|---|---|---|
| brain-assist | 188 s | 113 s (`-n 4`: 79 s, 1.8 GB) | 0.8 / 1.5 GB | 6768 passed, 13 skipped (same) |
| mem0-api | 29 s | 14 s | 0.2 / 0.6 GB | 2142 passed, 4 skipped (same) |
| code-runner | 38 s | 15 s | 0.2 / 0.4 GB | 2055 passed, 4 skipped (same) |

Random order with `-n 3`: mem0-api and code-runner green; brain-assist exposed
`test_auto_thinking_bad_default_level_ignored` (fixed by §701, which must be merged first).
