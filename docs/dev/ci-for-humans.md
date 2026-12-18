# CI for humans

The whole flow in ten lines. Policy and details: [ci-policy.md](ci-policy.md).

1. Run `scripts/precheck.sh` locally, then push. One feature, one pull request.
2. Every push runs only the **light checks** (about a minute; `Gates` and friends).
3. When the branch is ready, add the label `ci:full` **once** (or mark the draft ready).
4. That starts **Full CI**: `Tests / ...`, `Build images / ...` and `Android / ...`, run on GitHub-hosted runners.
5. `Checks result` is the one job that summarises everything. It sets the commit status `Full CI`.
6. Merge only when `Full CI` is green. Pull requests are merged one at a time (the merge train was removed).
7. Fork pull requests run the light checks only; a maintainer reads the diff, adds `ci:full` and merges by hand.
8. Docs-only changes need no heavy run: `Full CI` is set to success ("not needed").
9. Red run: see below. Fixed? Push; do **not** add `ci:full` again, the label is still there.
10. Never re-run a red heavy job without reading why: minutes are limited.

## What each check means

| Check | Meaning |
| --- | --- |
| `Gates` | Fast, always on: secrets, licences, SPDX headers, version pins, lint. If red, nothing heavy runs. |
| `Tests / ...` | Python suites (matrix on the supported versions) and the `eri-pi` tests. |
| `Build images / ...` | Docker build of only the images whose paths you touched. |
| `Android / ...` | Gradle build and tests of only the Android apps you touched. |
| `Checks result` | Summary of all the above. Required to merge. |
| `Full CI` | Commit status. `pending` = heavy part not requested yet; `success` = all green. |

## How to read a red run

Open the run and read the **top of the `Checks result` summary**, section
"First real failure":

- **Job / step**: the earliest job that really failed.
- **Error**: the failing test id (`FAILED path::test`) or the first error line.
- **Class**: `test failure` (fix the code) or `infrastructure (network/registry/runner)`
  (a re-run usually fixes it).
- Jobs listed as **cancelled by fail-fast, not broken** were stopped on purpose after the
  real failure, to save runner minutes. Ignore them.

`Full CI` carries a machine-parsable description: `full: tests=<x> images=<y> android=<z>`
(each `success`, `failure`, `cancelled` or `skipped`).

## How to re-run

- Infrastructure failure: `gh run rerun <run-id> --failed` (only the failed jobs; wait until
  the run has finished). The run id is in the summary and in the URL.
- Test failure: fix, run `scripts/precheck.sh`, push. A new run starts by itself.
