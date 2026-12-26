# CI: testing what main will really be

Companion to [ci-policy.md](ci-policy.md) (what runs on a pull request) and [ci-for-humans.md](ci-for-humans.md).
This page is about one gap: **two pull requests that are each green alone can make main stop compiling.**

## What happened (2026-12-25)

A pull request run tests `refs/pull/<N>/merge`: the PR merged into the `main` that existed when the run started. If
another PR lands afterwards, the first one is not tested again on top of it. The `main` ruleset has
`strict_required_status_checks_policy: false` ("require branches to be up to date" is off), so GitHub lets it merge.
The merged tree was never built by anyone, and main stopped compiling.

Note on re-runs: re-running a PR's jobs reuses the merge commit the original run computed. Do not count on a re-run to pick
up a newer main; a new push (or closing and reopening the PR) recomputes it. (GitHub's docs do not spell this out; check it
before building a procedure on it.)

## What was added: the post-merge guard

| Piece | What it does |
|---|---|
| `.github/workflows/main-guard.yml` | On every push to main (and by hand): `cargo check --locked --workspace --all-targets`; `compileall` plus `pytest --collect-only` of the suites of `tests.yml` (a renamed function that another PR still imports fails at collection); a debug compile of every Android app, only when the push touched the Android paths. No tests, no images, no shortcut for "same files as the PR head". |
| `.github/workflows/main-watch.yml` | When `Publish` or `Android apps (main)` ends red on main, reports it the same way. Before, that red was visible only in the Actions tab. |
| `.github/scripts/main-red-notify.sh` | Red: opens (or comments on) one issue labelled `main-red`. Green: comments and closes it. If the repository secret `MAIN_GUARD_NOTIFY_URL` is set (an ntfy-style URL), it also sends a high-priority push. Unset = issue only. |

It runs after the merge, so it does not stop a bad merge: it shortens the time main stays broken from "whoever looks"
to minutes, and says which merge did it (`cancel-in-progress` is false, one verdict per push). It is not a required check.

To get the push notification: add the secret `MAIN_GUARD_NOTIFY_URL` (Settings, Secrets and variables, Actions).

## Can a PR be tested on the real merge result? Options

1. **Require branches to be up to date** (`strict_required_status_checks_policy: true` in the `main` ruleset). Smallest
   change, closes the gap completely, costs the most: after every merge each open PR must be brought up to date and its full
   CI (30 to 45 minutes) rerun. With many PRs open at once and a rule against `update-branch` it serialises everything.
   Reasonable only if few PRs are open at a time.
2. **Merge queue** (`merge_group` event). The queue builds a temporary branch of main plus the queued PRs and runs CI on
   it before merging. It is the standard answer to this problem, but **check first that it is available**: the repository is
   owned by a user account (API: `owner.type = User`), and as far as I know merge queues are offered only on organisation-owned
   repositories. I could not confirm this from the documentation; the owner can see it at once in Settings, Rules: if
   "Require merge queue" is missing, option 2 does not exist. If it is available, `pr.yml` would need, at least:
   - a `merge_group: types: [checks_requested]` trigger (without it the required check never reports and the merge hangs);
   - a concurrency group that is not `pr-${{ github.event.pull_request.number }}` (empty on a queue run, so every queue run would
     share one group and cancel the others);
   - a fix for the `modo` job, which asks `pulls/$NUMERO/files` for the changed files (no PR number on a queue run: use
     `base_sha...head_sha`);
   - a check that gitleaks-action and `build-una-volta.sh` / `piano` handle the `merge_group` event;
   - `Checks result` must report on queue runs.
   Running the whole 45-minute CI twice (PR and queue) is not worth it. The cheap form is a queue run that calls only the jobs of
   `main-guard.yml` (it already has `workflow_call`): compile everything on the merged tree, 10 minutes.
3. **Only the guard** (this change). Accepts that a conflict reaches main, and makes it visible fast. Combine with a rule: when
   the issue `main-red` is open, nothing else merges until it is fixed or reverted.

Recommendation: keep the guard (done); if merge queues are available, add the light `merge_group` run in option 2; if not,
use option 1 only in busy periods, or add a cheap pre-merge step to the merge script (merge main into a scratch branch and
`cargo check --workspace --all-targets` before calling the merge API). The owner decides; nothing here changes the ruleset.

Also worth a look by the owner: the ruleset has `required_linear_history` while pull requests are merged with merge commits.

## Stacked pull requests

`pr.yml` runs only for pull requests whose base is `main`. A PR whose base is another PR's branch gets no CI until GitHub
retargets it to main (the `edited` event handles that). Its first CI therefore tests it against main after the base merged,
which is the right tree; but nothing tests the stack as a whole before then.
