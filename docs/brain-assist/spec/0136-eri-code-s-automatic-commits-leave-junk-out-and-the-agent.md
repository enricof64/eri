## 136. ERI Code's automatic commits leave junk out, and the agent resets its own session branch (2026-10-30, branch `fix/code-wip-guard`)

**Why.** A Full-auto session on an Android fork built inside the sandbox: a JDK, the Android SDK, a Gradle home,
temporary folders and the APKs, all untracked under `/work` (`.toolchain/`, `.gradle-home/`, `.sqltmp/`,
`.gradletmp/`, `build/`). Its real commits were already published with `git_publish` (§124.1). Then `open_pr`
pushed the session branch, and its WIP fallback (`commit_all`, `git add -A` minus `.uploads`) swallowed ~70,000
files and 46 MB of binaries. The push of that commit died on a `UnicodeDecodeError` ~12.8 MB into the runner's read of
the commits (git output decoded as strict UTF-8). The agent rightly refused the workarounds (the sandbox's `.git` is
read-only, host plumbing is refused by §124.3) and could only ask the owner to run `git reset --hard` in a host
terminal. ERI Code now does all of it itself.

### 136.1 Automatic commits never sweep junk in

`workspace.stage_auto` stages «every change» for the runner's automatic commits — the WIP fallback of a push and of
`open_pr`, Task checkpoints, «Tieni», «Apri PR», a new project's publish (`commit_all`) — and for `git_publish` /
`git commit` with no paths (`commit_staged`, stage `all`):

- tracked changes and removals (`git add -u`) and the removals the sandbox staged itself (§124.1);
- untracked files, except: anything under a toolchain/cache folder (`EXCLUDED_DIRS`: `.toolchain`, `.gradle-home`,
  `.gradle`, `.gradletmp`, `.sqltmp`, `node_modules`, `.venv`, `__pycache__`, `.pytest_cache`, `.mypy_cache`,
  `.ruff_cache`, `.cxx`, `.kotlin`) or a build folder (`build`, `target`, `dist`, `out`, `.next`), binaries
  (`*.apk`, `*.aab`, `*.ap_`, `*.dex`, `*.class`, `*.so`, `*.o`, `*.a`, `*.dylib`, `*.dll`, `*.exe`, `*.pyc`,
  `*.pyo`, `*.keystore`, `*.jks`), and any file larger than `CODE_AUTOCOMMIT_FILE_MB` (default 5);
- never `.uploads/` (§124.2).

Then the totals: a staged set above `CODE_AUTOCOMMIT_MAX_FILES` (default 2000) or `CODE_AUTOCOMMIT_MAX_MB` (default
50) is unstaged and refused (`AutoCommitRefused`). What was left out is reported («N untracked file(s) left out:
412 under build/ (…); 3 *.apk (…); 1 larger than 5 MB (…)») to the agent (`git_publish`, the runner's `git commit`,
`open_pr`, `git push`) and to the owner (the end-of-session answer: `skipped`, `commit_refused`). A refused WIP is not
fatal: `open_pr` and `git push` push what is already committed and say no WIP was made; «Tieni» / «Apri PR» keep the
worktree folder (`worktree_kept`) whenever files were left out, so nothing is lost with it; a checkpoint emits the
error.

`git_publish(paths=[…])` stays explicit: a file named exactly is committed whatever it is (some repositories commit a
prebuilt `.so` or a `dist/`); junk found inside a named folder is left out and reported. The repository's
`.gitignore` is never edited.

The toolchain/cache folders of `EXCLUDED_DIRS` are also written to the common git dir's `info/exclude` together with
`.uploads/` (`exclude_uploads`, same rules: as the git dir's owner, never through a symlink, idempotent, at session
start, every run, every upload), so `git status` stays readable and no `git add -A` sees them. Build folders and
binaries are not written there: a repository may want a new file under `build/`, and an ignored path cannot be added
by name.

### 136.2 `git_reset_session` — the runner resets the session branch

A Pi tool (`eri.forge`, op `reset`; worktree sessions; refused in Plan). Parameters: `to` (a commit id; default: the
forge's tip of the session branch), `clean` (default false). The runner, which owns the worktree's git dir, fetches
the forge's branch (`refs/eri/verify/<branch>`) and resets the SESSION branch to its tip, or to `to` when it is that tip
or one of its ancestors; a branch never pushed can only go back to the session base. Refused: a branch outside
`eri/code/…`, `main`, `master`, the base, HEAD not on the session branch, a `to` that is not on the forge's history
of the branch (`workspace.reset_plan`).

The reset (`workspace.reset_apply`) keeps the old HEAD as `refs/eri/backups/reset/<branch>/<time>` when commits are
dropped, the uncommitted changes of tracked files as a snapshot (`refs/eri/snapshots/…`, tracked files only), then
`git reset --mixed` + `git checkout-index -a -f`: the tracked files follow the target and files only the dropped
commits tracked stay on disk, untracked. `clean: true` also removes the untracked files that are not ignored
(`git clean -fd`; never `.uploads/`, never the excluded toolchains). It is refused if HEAD moved since the check.

**Approval.** Nothing to discard (already equal, or a fast-forward with no uncommitted changes and no `clean`
deletion) runs at once (an `auto_approved` step). Anything that drops commits, uncommitted changes or files asks the
owner's phone (the normal approval card: the commits dropped and whether they are on the forge, the files discarded
or removed) in EVERY mode, Full-auto included — one tap in the app, never a terminal — and is logged as a risky
`git_rewrite`. The answer lists the dropped commits and the backup ref.

### 136.3 Output that is not UTF-8

Every git command of the runner (`workspace.run`, `gitsafe.push_config_problems`, `paths._git`) decodes its output as
UTF-8 with `errors="replace"`: a log or patch of binary files never raises, the privacy scan still reads all of it
(it is not truncated: a truncated scan would skip commits), and every error message stays clipped as before.

### 136.4 The agent is told

`GIT_NOTE`: toolchains, caches, build outputs, binaries and big files are kept out of git automatically (build in
`/work` freely; publish one by its exact path if it belongs to the repository); to drop broken or unpushable local
commits, or to reset/clean the session worktree, use `git_reset_session`, which asks the owner's phone when it
discards anything; never ask the user to run git in a host terminal. The `host_exec` refusal of §124.3 names the new
tool, and `open_pr`'s description says what its WIP leaves out.

Code: `code-runner/code_runner/workspace.py` (`stage_auto`, `drop_junk_staged`, `junk_reason`, `skip_summary`,
`AutoCommitRefused`, `commit_all`, `commit_staged`, `exclude_uploads`, `reset_plan`, `reset_apply`, `snapshot`'s
`tracked_only`, `run`), `sessions.py` (`_git_reset_session`, `_push_session`, `_wip_note`, `_left_out`, the
end-of-session actions, `_checkpoint`, `_git_publish`, `_runner_commit`), `config.py` (`CODE_AUTOCOMMIT_FILE_MB`,
`CODE_AUTOCOMMIT_MAX_FILES`, `CODE_AUTOCOMMIT_MAX_MB`), `engine.py` (`FORGE_TOOLS`, `GIT_NOTE`), `autorules.py`,
`gitsafe.py`, `paths.py`, `eri-pi/core/src/runner/gate.ts` (`git_reset_session`, `open_pr`'s description). Tests:
`code-runner/tests/test_wip_guard.py`, `test_uploads.py`, `eri-pi/core/test/runner-gate.test.ts`.

