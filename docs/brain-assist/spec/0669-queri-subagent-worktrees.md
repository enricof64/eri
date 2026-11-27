## 669. QuERI sub-agents in separate worktrees (2026-11-27, branch `feat/queri-subagent-worktrees`)

`task {worktree: true}` (or `worktree: true` on one item of `tasks`) gives each agent that can change files its own git worktree and branch, so several children edit one repository in parallel without stepping on each other. Code: `eri-pi/core/src/worktree.ts`, used by `subagents.ts`.

### 669.1 Contract

- **Base and place.** A checkout of the repository's HEAD at `<home>/.eri/worktrees/<repo>-<id>` (never inside the agent directory, which the policy keeps unwritable: it would block every write of the child; a fallback under the system temp folder if the two overlap), on a new branch `eri/<agent>-<id>`. The parent's uncommitted changes are NOT in it: say so in the brief if they matter.
- **The child.** Runs with that folder as its working directory, so for the permission layers it is its project; the mode is still never wider than the parent's current one, and it still cannot ask. Read-only agents (`scout`, `planner`, `reviewer`) ignore the flag and run in the folder itself.
- **At the end.** Leftover changes are committed on the branch with the person's OWN git identity and the person's commit trailers from the profile (`commitTrailers`, nothing hardcoded); with no identity configured nothing is invented: the changes stay uncommitted and the result says so. A worktree where nothing changed is removed with its branch. Otherwise it is kept and the result gives the branch, the folder, `git diff --shortstat`, and the commands to review, merge (`git merge <branch>`) and remove it (`git worktree remove`). The merge is the parent's: it goes through the usual `bash` permissions.
- **Safety of git.** Every git call uses checkpoints.ts's `safeEnv` (no fsmonitor, no hooks, no clean/smudge/textconv programs from the repository's config).
- **Failures** (not a git repository, no commit yet, git refuses) fail that one agent with the reason; the others run.
- **Not done, on purpose.** No automatic merge; no cleanup of kept worktrees (the person removes them); no copy of the parent's uncommitted changes; no `isolation` for agents defined in `.eri/agents` beyond this flag.

### 669.2 Tests and what is verified

`core/test/worktree.test.ts`, on real temporary repositories: creation outside the agent dir and without the parent's dirty changes; nothing changed removes both folder and branch; leftovers committed with identity and trailers (the parent's branch does not move); no identity leaves them uncommitted and says so; the failure reasons; the `task` tool with two writers and a scout (own folders, two branches each holding its file, the repository folder untouched) and a call outside a repository. Not verified: a live model delegating with the flag; Windows (paths are built with `path.join`, git is the real thing).
