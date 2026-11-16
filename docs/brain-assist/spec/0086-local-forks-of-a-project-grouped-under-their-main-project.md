## 86. Local forks of a project: grouped under their main project, with their state and a safe cleanup (2026-10-18, branch `feat/code-forks`)

Before: the ERI Code picker listed every top-level folder of `CODE_ROOT`. Linked worktrees were hidden, but a second
clone of the same repository (`wt-…` copies) showed up as one more project, and nothing told which of the hundreds of
worktrees were already merged. Modules: code-runner `forks.py` (new), `paths.py`, `api.py`, `sessions.py`,
`config.py`; brain-assist `code/forks.py` (new), `work_hub.py`; dashboard `js/chat/forks.js` (new), `code-ui.js`,
`tabs/progetti.js`, `work/api.js`, nginx; Android `core:model` (`Code.kt`), `core:network` (`CodeApi`, `WorkApi`),
`app-chat` (picker), `androidApp` (Lavoro «Codice»).

### 86.1 Detection (code-runner owns the filesystem)

- A **fork** is a linked worktree in the root (its `.git` is a file; `commondir` names the main repository), wherever
  its main checkout lives, or a **clone** of the same remote as a main project (another top-level repo whose origin is
  the same repository: `host/owner/name`, lowercase, no `.git`, no credentials; https, ssh and scp-like are equal).
- The **main project** of a remote is one checkout in the root: the one owning most worktrees in the root, then one not
  named like a worktree (`wt-…`), then one named like the repository, then by name. Main repositories outside the root
  whose worktrees live in it are listed in `CODE_FORKS_EXTRA_REPOS` (mounted at the same path; never under the platform
  profile's forbidden workspace roots, `unraid`: `/mnt/user`): they are never forks themselves, their worktrees join the main project of the
  same remote. A worktree whose main repository is not reachable is counted (`unreachable`) and never touched.
- `GET /projects` (picker) groups by default (`group_forks=true`): forks are left out of the top level and each main
  project row carries `forks: <count>` (cheap: file reads and one `git config` per checkout). `group_forks=false` or
  `include_worktrees=true` give the old listing.

### 86.2 States

Per fork the runner reports `branch, head, last_commit, default_branch, ahead, behind, dirty, changes, unpushed,
upstream, upstream_gone, pr, merged_by, state, cleanable, blocked[]` (git read-only, `GIT_OPTIONAL_LOCKS=0`, eight in
parallel, the scan cached 60 s, a cleanup always rescans).

- `merged` («già unito») — every proof covers the tip, so a merged fork holds nothing beyond what was merged:
  `ancestry` (tip is an ancestor of `origin/<default>` or the local default branch), `cherry` (`git cherry`: every
  commit has an equivalent there — a rebase, or the squash of a one-commit branch), `squash` (the patch-id of the
  whole branch diff from the merge-base equals one of the last 1500 commits of the default branch — also when the branch
  is gone upstream), `pr` (its PR is merged AND the PR head is exactly the fork's tip). Git-only proofs wait
  `CODE_FORKS_GRACE_H` (6 h) after the last activity: a worktree just created from `main` is an ancestor of it too.
  The default branch itself is never «a merged fork».
- `abandoned` («abbandonato») — not merged, no open PR, last commit older than `CODE_FORKS_STALE_DAYS` (30). Shown only,
  never removed automatically.
- `active` («attivo») — everything else.

PRs come from brain-assist, read with the caller's own connection (personal: the owner's; work space: the space's,
§54.7): `GET /repos/{o}/{r}/pulls?state=all` (Forgejo `limit`), at most 3 pages, through `forge_view._get` (ETag,
rate-limit pause, no redirects, the token never logged), cached like the «Codice» view, only PRs opened from the repo
itself (not from someone's fork), per branch the open one, else the newest merged, else the newest. The runner
receives them as `prs: {"*": {branch: {number, url, state, merged, head_sha, title}}}` (`head_sha` must be hex).

### 86.3 Cleanup (safe rules, checked again by the runner on every call)

A fork is `cleanable` only when it is `merged`, clean (no uncommitted or untracked file), inside the root, not the main
checkout, not the folder of an ERI Code session that is not finished (its worktree, or the repo it branched from), and:
for a worktree not `locked`; for a clone no stash, no worktree of its own and no other local branch with commits no
remote (nor the default branch) has. Then:

- worktree: `git worktree remove <path>` **without `--force`** (git refuses a dirty one again), `git branch -d`, and
  `-D` only when the merge was proven (squash, PR, cherry, or merged into origin's default branch but not into the
  main checkout's HEAD) — never the default branch — then `git worktree prune`; git runs as the owner of the repo's
  `.git`;
- clone: moved (rename, same filesystem) to `<root>/.trash/forks/<date>-<name>`, deleted after `CODE_FORKS_TRASH_DAYS`
  (30, like the rest of the 30-day trash), never `rm` on the spot.

Every step is a JSON line in `<CODE_STATE_DIR>/forks.log` (who, path, branch, head, proof, each git step's exit code;
no secrets) and the runner's log. `GET /forks/log` returns the last ones.

**Scheduled cleanup**: `CODE_FORKS_AUTOCLEAN=1` (off by default) applies the same rules daily
(`CODE_FORKS_AUTOCLEAN_INTERVAL_S`, at least 1 h) to every project with git-only proofs, then purges the old trash;
the result is in `autoclean.last_result` of every scan (`removed` paths, `errors`, `skipped` counts).

### 86.4 API

code-runner (bearer `CODE_RUNNER_TOKEN`):

| | |
|---|---|
| `POST /forks/scan` `{project? (folder) \| key? (remote key), prs?, fresh?}` | `{projects: [{key, url, path, default_branch, counts: {active, merged, abandoned, cleanable, merged_dirty}, forks: [...]}], unreachable, autoclean, stale_days}` |
| `POST /forks/cleanup` `{project \| key, paths? (empty = every cleanable fork), prs?, dry_run?, who?}` | `{removed, skipped: [{path, reasons}], errors, trash_purged}`; a path that is not a fork of the project is `not_a_fork` |
| `GET /forks/log?limit=` | the last cleanup steps |

brain-assist:

| Route | Who |
|---|---|
| `GET /v1/code/forks?project=<folder>[&fresh=true]` | personal: the ERI Code owner (`require_code`); work space: the folder must hold one of the space's projects (§55), code permission |
| `POST /v1/code/forks/cleanup {project, paths?}` | as above; in a work space also a space owner/admin (`code.forks_forbidden`) |
| `GET /v1/app/spaces/{sid}/projects/{pid}/forks[?fresh=true]` | Lavoro, in the space: code permission on the project; `{available, project, forks, counts, can_clean}`, `reason: no_local_repo` when no local folder holds the primary |
| `POST /v1/app/spaces/{sid}/projects/{pid}/forks/cleanup {paths?}` | code permission and a space owner/admin |

Absolute server paths never reach a client (a fork outside the root shows its name; its `main` is `null`). The cleanup
is a user action on clean, merged copies only (nothing is lost), so it has no phone approval; it is logged with the
person's name. nginx lets the dashboard reach `code/forks`, `code/forks/cleanup` and the two Lavoro paths only.

### 86.5 Clients

- **Picker** (web «Nuova sessione», ERI Chat Android «Scegli progetto»): only main projects at the top level; a project
  with forks has a chip «N fork attivi»; tapping it lists them (branch, age of the last commit, ↑ahead ↓behind, pulito /
  modifiche non salvate, PR with its state, «già unito» / «attivo» / «abbandonato», why a merged one is kept) with
  «Pulisci» on each cleanable fork and «Pulisci i fork uniti», each after a confirmation; the result is shown and the
  list reloaded.
- **ERI Brain Lavoro** (web project page and Android project screen, «Codice»): a «Fork» card with the same list; the
  buttons only for a space owner/admin (others read «La pulizia dei fork è riservata…»).

### 86.6 Tests

- code-runner `tests/test_forks.py` (real git in a tmpdir, «Acme Care»): remote key forms; the picker hides forks and
  counts them; detection of worktrees and a second clone; states `ancestry`, `squash` (a squash-merged branch never
  merged by ancestry), `pr` only for the exact tip, open PR never abandoned, `abandoned` by age, the grace period;
  cleanup removes only merged-and-clean forks (branch `-D` in the squash case), never the main checkout or a path that
  is not a fork, never a dirty one, never one with a commit after the merge, never a running session's folder; dry run;
  a clone with an unpushed branch is kept; trash retention; unreachable worktrees; extra repos; the API with auth and
  validation; the scheduled cleanup off by default and safe when on.
- brain-assist `tests/test_code_forks.py`: PRs from the owner's connection (merged one chosen, a fork's PR ignored,
  cached); another person refused; a work space member reads only the space's projects, cleaning needs a manager; the
  Lavoro routes (code permission per project, outside the space 404, no local repo).
- dashboard `tests/forks.test.mjs` (states, order, detail line, escaping, https-only links, no actions read-only) and
  `tests/spaces.test.mjs` (the nginx allowlist).
- Android `core:network` `CodeApiTest.forksReadsTheListAndCleanupSendsTheProject`; `app-chat` `CodeForksTest` (rules,
  the chip loads once, cleanup then reload, errors).

