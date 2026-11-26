## 663. QuERI checkpoints and /undo (2026-11-26, branch `feat/queri-undo`)

The `eri` CLI takes a snapshot of the working tree before every user turn in a git repository and offers `/checkpoints` and `/undo [N]`. Code: `eri-pi/core/src/checkpoints.ts`, CLI only. The idea comes from Pi's `git-checkpoint.ts` example (MIT); the mechanism is different.

### 663.1 Contract

- **Snapshot.** A commit made from a temporary index (`GIT_INDEX_FILE`) with `git add -A`, `write-tree`, `commit-tree`, kept under `refs/eri/checkpoints/<session>/<n>` (not pushed by default). The real index, the branch, HEAD and the stash list are never touched. Ignored files are not in it; untracked files over 5 MB are left out. No snapshot when the tree is the same as the last one, outside git, or when git fails (the turn goes on). The commit message is the first 80 characters of the prompt.
- **Safety of git itself.** Every call runs with command-scope config that switches off `core.fsmonitor`, hooks, `filter.*.clean|smudge|process`, `diff.*.textconv|command` (the approach of code-runner's `gitsafe.py`), plus `GIT_OPTIONAL_LOCKS=0`. Only plumbing commands run, so no hook can fire.
- **`/checkpoints`** lists them: number, time, files changed until the next one, first words of the prompt.
- **`/undo [N]`** (default 1) puts the files back as they were before the N-th last turn. It shows `git diff --stat` and asks (no terminal: refuses). It changes only the files that differ between that snapshot and now: files created since are deleted, the others rewritten (mode and symlinks kept), always inside the repository and never under `.git`. No `reset`, no `checkout`, no branch change. A snapshot of «now» is taken first, so the undo can be undone with another `/undo`.
- **Cleanup.** At session start refs older than 14 days are removed, and each session keeps its newest 50. `ERI_NO_CHECKPOINTS=1` turns it all off.
- **Not done:** ignored files, big untracked files and anything outside the repository are not covered; a file changed by the person while the turn ran is restored too (the stat shows it); submodules are skipped.

### 663.2 Tests and what is verified

`core/test/checkpoints.test.ts`, on real temporary repositories: snapshot leaves status/HEAD/stash untouched and skips ignored and big files; a repository whose config names programs does not run them; restore of edits, deletions, creations, modes and symlinks; pruning; the two commands including undo of an undo and a refused confirmation; not a git folder.
