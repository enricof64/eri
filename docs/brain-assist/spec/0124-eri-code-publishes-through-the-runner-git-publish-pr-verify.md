## 124. ERI Code publishes through the runner: `git_publish`, `pr_verify`, `.uploads` never in git (2026-10-29, branch `feat/code-publish-tools`)

**Why.** A Full-auto session asked to «remove my screenshots from GitHub» ran ~90 steps and ended with
the file still on the default branch. What happened, from its events: the agent staged the removal in the
sandbox (`git rm --cached`, which only writes the worktree's index, mounted rw) and committed with
`git commit -m`; the runner's commit (§83.3) reset the index before staging, so the removal was lost and
only `.gitignore` was committed. The chat attachments (`.uploads/`) had been committed too: the exclusion of
§25.18 ran `git` as root on a worktree owned by the share's user, git refused it («dubious ownership») and
the error was swallowed, while the WIP fallback (`commit_all`) staged everything. With no tool to publish,
the agent improvised through `host_exec`: `docker cp` of git objects out of the sandbox, commit objects built
with `printf`, `git update-ref`, the remote session branch deleted and recreated with `gh api`, a PR whose
diff was only `.gitignore`, merged with `gh pr merge` past the runner's CI check. It reported «done»
without checking the merged branch.

### 124.1 `git_publish` — commit and push exactly the sandbox's HEAD

A Pi tool (`eri.forge`, op `publish`; worktree sessions). Parameters: `message`, `paths` (default: every
change), `remove` (paths to stop tracking, `git rm --cached -r`: the local copy stays), `push` (default
true), `force` (default false). The runner commits on the session branch (`workspace.commit_staged`:
privacy-guard on the staged diff and the message, hooks off), then pushes HEAD to the session branch with
its own credential (`workspace.push_to`; never another branch — a branch outside `eri/code/…`, the base,
`main` or `master` is refused), then reads the forge's branch tip (`git ls-remote`) and answers «verified»
only when it is exactly the local HEAD. Approval: the push category of the ask list (§25.22) — the session
branch is `push_branch`, `force` is `force_push` (the remote branch is saved first, as for `git push -f`).
Plan refuses it. Without message/paths/remove it only pushes what is already committed.

`commit_staged` now keeps what the sandbox staged as removed (`git diff --cached --diff-filter=D` before the
reset, re-applied after staging): the incident's `git rm --cached` + `git commit -m` commits the removal.
A `git rm … && git commit` chain is still refused by the commit grammar, whose message now points to
`git_publish(remove=…)` and to a `git rm` run on its own. A removal whose file is still on disk and not
ignored is reported (a later commit of all changes would add it back).

### 124.2 `.uploads/` never enters git

- `workspace.exclude_uploads` runs git hardened (`safe.directory`, as the git dir's owner), writes the
  common git dir's `info/exclude` (never through a symlink, chowned to that owner) and returns whether the
  exclusion is in place. It runs at session creation, at every run and on every upload. The repository's own
  `.gitignore` is never touched.
- `commit_all` (the WIP fallback, Task checkpoints, «Tieni», «Apri PR») and `commit_staged` unstage
  `.uploads` before committing.
- Every push (`workspace.push`) refuses when the commits from the session base to HEAD add or touch a file
  under `.uploads/`, and says why: removing it in a new commit is not enough, the branch must be rebuilt
  without it, which is the owner's decision. `git_publish` refuses `paths`/`remove` under `.uploads/`.

### 124.3 The agent is told, and the server refuses the workarounds

- `GIT_NOTE`, appended to every session's system prompt (both regimes): use `git_publish`, `open_pr`,
  `pr_status`, `merge_pr`, then `pr_verify`; never hand-craft git objects, copy `.git` data between
  containers, delete or recreate remote branches, or use `host_exec`/`gh`/the forge API for the session's
  git or PR work; if a tool refuses, stop and tell the owner. `.uploads/` is never committed. Removing a file
  in a new commit does not remove it from the history: say so, and never rewrite history or force-push
  without the owner's explicit decision.
- `host_exec` (any mode, before the ask list) refuses (`autorules.host_git_workaround`): git plumbing
  (`commit-tree`, `hash-object`, `mktree`, `write-tree`, `update-ref`, `update-index`, `read-tree`,
  `fast-import`, `filter-branch`, …), `docker cp` of `.git` data, `gh api …git/refs…`, and — when the command
  or its cwd names the session's worktree/repository (runner or Docker-host path) or its `owner/repo` —
  `gh pr merge|create|close|edit|ready` and git writes (`push`, `commit`, `reset`, `rebase`, …). Read-only
  commands are classified earlier and still run.
- `pr_status` lists the files the PR changes (`forges.pr_files`, GitHub and Forgejo
  `GET /repos/{o}/{r}/pulls/{n}/files`).
- A repository with no CI configured at the session HEAD (`workspace.has_ci_config`: `.github/workflows`,
  `.forgejo/workflows`, `.gitea/workflows`, Woodpecker, Drone, GitLab CI) is not «waiting for CI»: the
  `ci_none` blocker is dropped (`ci.configured: false`), for `merge_pr` and for the app's «Mergia». Any other
  blocker stays — required checks of a protected branch show as `not_clean` and still block. `merge_pr`'s
  description now says what the code does: Classic asks every merge, Semi-auto a merge into the default
  branch, Full-auto none (§25.22).

### 124.4 Commit authorship

The runner's commits (`commit_staged`, `commit_all`) are authored, and committed, by the person the session
works for, never «ERI Code <eri-code@localhost>» when an identity is known, and with no AI attribution:

1. the identity brain-assist sends with a token (`author: {name, email}` in the answers of
   `POST /v1/code/github-app/token` and `POST /v1/code/internal/forge-token`): the person's «Connetti
   GitHub» (`gh_users`: `<gh_id>+<login>@users.noreply.github.com`), or the saved connection's profile
   (`check_token` now stores `user_id`, `name`, `email` of the forge's `/user`; GitHub without a public
   email: the noreply address from id and login). A work space's App installation token carries none. The
   runner keeps only the identity, per session (`forges.AUTHORS`, then `meta.author`), never the token. The
   first runner commit of a session asks brain-assist once when nothing is known yet;
2. `CODE_COMMIT_AUTHOR` (`Name <email>`);
3. `CODE_GITHUB_USER_NAME` / `CODE_GITHUB_USER_EMAIL` when both are set;
4. else `CODE_GIT_NAME` / `CODE_GIT_EMAIL` as before.

`email` and `user_id` are not shown in the connection's public `check` (a space may list a linked row).

### 124.5 `pr_verify` — the result, checked on the forge

A Pi tool (op `verify`; read-only, no approval, allowed in Plan). It fetches `branch` (default: the base
branch) from the forge now into `refs/eri/verify/<branch>` and checks every path of `removed` is absent and
every path of `changed` has the blob of the session's HEAD; with no paths, every change the session
committed (`base..HEAD`, D = removed). It answers per path, then «VERIFIED» or «NOT VERIFIED» (the agent
must not report the task as done). A removed path still reachable in the branch's history is reported with
the rule of §124.3: tell the user; a rewrite and force-push is the owner's decision.

Code: `code-runner/code_runner/sessions.py` (`_git_publish`, `_pr_verify`, `_pr_files_text`, `_author`,
`_resolve_author`, the `ci_none` rule in `_pr_status`, the `host_exec` refusal), `workspace.py`
(`commit_staged`, `commit_all`, `exclude_uploads`, `uploads_guard`, `remote_tip`, `fetch_verify_ref`,
`has_ci_config`), `forges.py` (`pr_files`, `AUTHORS`), `autorules.py` (`host_git_workaround`, the commit
grammar's hint), `engine.py` (`FORGE_TOOLS`, `GIT_NOTE`), `config.py` (`CODE_COMMIT_AUTHOR`),
`eri-pi/core/src/runner/gate.ts` (`git_publish`, `pr_verify`, `merge_pr`'s description), brain-assist
`assist/code/forges.py` (`check_token`, `author_of`, `forge_for`), `github_users.py` (`author`),
`github_app.py`. Tests: `code-runner/tests/test_publish_tools.py`, `test_host_access.py`,
`test_agent_commits.py`, `eri-pi/core/test/runner-gate.test.ts`, brain-assist `tests/test_code_forges.py`,
`tests/test_github_connect.py`.

