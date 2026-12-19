# CI for humans

The whole flow in ten lines. Policy and details: [ci-policy.md](ci-policy.md).

1. Run `scripts/precheck.sh` locally, then push. One feature, one pull request.
2. A **draft** pull request runs only the **light checks** (about a minute; `Gates` and friends). Use drafts for work in progress.
3. A pull request that is **not a draft** (opened ready, or a draft marked ready with `gh pr ready <N>`) runs the **Full CI** on every push: `Tests / ...`, `Build images / ...` and `Android / ...`. The label `ci:full` is no longer needed (it is accepted and does nothing).
4. A new push cancels the previous run of the same PR, so only the latest head costs minutes.
5. `Checks result` summarises everything and is **red unless the Full CI passed**. It also sets the commit status `Full CI`.
6. Merge only when `Checks result` is green. Pull requests are merged one at a time (the merge train was removed).
7. Fork pull requests run the same set on GitHub-hosted runners after GitHub's approval for outside collaborators (read-only token, no secrets).
8. Docs-only changes need no heavy run: `Checks result` is green with the light gates and `Full CI` is set to success ("not needed").
9. Red run: see below. Fixed? Push; the full run restarts by itself.
10. Never re-run a red heavy job without reading why: minutes are limited.

## What each check means

| Check | Meaning |
| --- | --- |
| `Gates` | Fast, always on: secrets, licences, SPDX headers, version pins, lint. If red, nothing heavy runs. |
| `Tests / ...` | Python suites (matrix on the supported versions) and the `eri-pi` tests. |
| `Build images / ...` | Docker build of only the images whose paths you touched. |
| `Android / ...` | Gradle build and tests of only the Android apps you touched. |
| `Checks result` | Summary of all the above. Required to merge. |
| `Full CI` | Commit status. `pending` = the PR is a draft (heavy part not run yet); `success` = all green. |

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
