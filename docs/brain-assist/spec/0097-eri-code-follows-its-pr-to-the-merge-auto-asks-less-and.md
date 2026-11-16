## 97. ERI Code follows its PR to the merge; Auto asks less and runs longer (2026-10-25, branch `feat/code-pr-auto-38-39`)

Tickets #38 (follow the PR and its CI, merge with approval, realign the local folder) and #39 (Auto: fewer
approvals, higher limits). Modules: code-runner `readonly.py`, `autorules.py` (new), `merging.py` (new),
`forges.py`, `sessions.py`, `api.py`, `engine.py`, `policy.py`, `config.py`; eri-pi `runner/gate.ts`;
brain-assist `code/service.py`, `code/routes.py`, `code/forge_view.py`, `code/texts.py`; dashboard
`js/chat/code.js`, `code-ui.js`, `tabs/lavoro.js`, nginx; Android `core:model` (`Code.kt`), `core:network`
(`CodeApi`), `app-chat` (Code header, approval card).

### 97.1 Read-only server commands: more of them without a tap

Once the server tools are on (§27.9), a provably read-only `host_exec` already ran without approval (§27.8).
The classifier now also admits:

- `ss` (never `-K`/`--kill`, `-D`, `-F`, `-N`, `-E`) and `ip` (only `a|addr|link|route|neigh|rule|maddr` with
  `show|list` or nothing; never `-b`/`-batch`, `-n`, `netns`, `exec`, `add`, `del`, `flush`, `set`…);
- `git status|log|diff|show|branch|tag|remote|rev-parse|describe|shortlog|ls-files|ls-tree` on the host,
  reversing «git never on the host» under these rules:
  - only from a known working directory that is **not** inside a tree the sandbox can write (projects root,
    runner state): a repository there could carry `core.fsmonitor`, drivers or hooks chosen by the sandbox;
  - never `-C`, `--git-dir`, `--work-tree`, `-c` (the repository is the one of the working directory);
  - never file content the secrets denylist would have stopped: `diff`/`show` only with `--stat`,
    `--name-only`, `--name-status`, `--numstat`, `--shortstat`, `--summary`, `-s`/`--no-patch`; no `-p`,
    `-u`, `-U<n>`, `-L`, `--patch`, `--word-diff`, `--textconv`, `--no-index`, `--show-signature`, `status -v`;
    no `show <rev>:<path>`, and every revision of `show` gets `^{commit}` appended (a blob id is never
    printed); `grep`, `blame`, `cat-file` stay asked;
  - the command runs as `git -c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat
    -c diff.external= --no-pager …` (code-hostd re-classifies exactly this form).

Everything else keeps asking (`docker restart`, `cat f > g`, pipes into writers, `-exec`).

### 97.2 The sandbox in Auto: fewer taps (`autorules.py`)

`policy.py` and its golden vectors are unchanged: they are shared with the `eri` CLI, where an install or
`python -c` on the person's own machine must keep asking. The runner relaxes, **only in the sandbox**:

| Command | Before | Now |
|---|---|---|
| `git fetch` / `git pull` of a named remote (or none), allowed options only, nothing chained | phone | free in Ask and Auto (logged «git fetch/pull») |
| `pip/npm/… install` in Auto, with `CODE_AUTO_REGISTRY_EGRESS=1` | phone in full access | free (logged) |
| `python -c` / `node -e` (inline interpreter code) in Auto | phone in full access | free (logged): `python x.py` never asked anyway |
| `git push` in Auto, worktree session, the session branch only (no force, no `+refspec`, no other branch, no `--all/--tags/--delete`, branch not `main`/`master`/the default) | phone | free: the runner pushes the session branch (§83.3) |
| push to the default branch, force push, merge of a PR, any server write | phone | phone (unchanged) |

A URL, `host:path`, `ext::`, `--upload-pack`, `-c`, shell syntax or chaining keeps the old answer. After the
session read private data (§83.2) every one of them asks again (the exfiltration guard wins) — **except a plain
`git fetch`/`git pull`** (#42, `policy._exfil_guard`): it only downloads from a named remote and cannot carry the
session's data out, so it keeps its normal decision (free); a URL, `git remote add`, a substitution still ask.
Since #42 the modes and their ask lists are those of §25.22.

### 97.3 Limits: higher, extensible, announced

- Defaults: one prompt `CODE_WALL_S=2700` (45 min, was 20) and `CODE_MAX_LLM_CALLS=150` (was 60); Auto per
  session `CODE_AUTO_MAX_WALL_S=10800` (3 h, was 1 h) and `CODE_AUTO_MAX_LLM_CALLS=500` (was 200).
  **Since #42 (§25.22)**: Semi-auto/Full-auto have no session cap (`CODE_AUTO_MAX_WALL_S=0`,
  `CODE_AUTO_MAX_LLM_CALLS=0`), the per prompt limits are a 24 h / 100000-call safety net, and the consecutive
  failures pause the session instead of stopping it. «+1 h» still extends a cap an operator set.
- «+1 h»: `POST /sessions/{id}/extend {by}` (brain-assist `POST /v1/code/sessions/{id}/extend`, owner or
  can-act member, no phone: it is the owner's own tap). It adds `CODE_EXTEND_S` (3600) and
  `CODE_EXTEND_LLM_CALLS` (150) to the Auto caps and to every prompt of the session, the running one
  included; event `extended {by, seconds, llm_calls}`; logged. A closed session answers 409.
- Early warning: event `budget_warning {limit: prompt_wall|prompt_calls|auto_wall|auto_calls, remaining,
  unit: s|calls}` once per limit (again after an extension) when `CODE_WARN_S` (300 s) or
  `CODE_WARN_LLM_CALLS` (10) are left and the limit is at least twice that. brain-assist pushes it when
  nobody watches the session («Mancano 5 min: «+1 h» per continuare»); the clients show a banner and the
  «+1 h» button.

### 97.4 The session's PR: status, CI, merge

- Runner `GET /sessions/{id}/pr` (GitHub, the credential of `_github_forge`: the GitHub App or the saved
  connection, §88/PR #10): `{available, pr {number, url, title, state, merged, draft, head, base, head_sha,
  mergeable, mergeable_state, changed_files, additions, deletions}, ci {state: success|failure|pending|none,
  total, passed, failed, pending, failed_checks[{name, url, summary}]}, merge_ready, blockers, checked_at}`.
  CI = check runs + commit statuses of the head. Blockers: `merged`, `closed`, `ci_failed`, `ci_pending`,
  `ci_none`, `conflicts`, `not_clean`. A draft with green CI and `mergeable: true` is ready (the merge marks
  it ready first, then requires `clean`). The compact status is kept in the session (`pr`, event `pr_status`).
- Agent tools (eri-pi `gate.ts`, `eri.forge`): `pr_status` (read-only, the failed checks with their summary
  and link: the agent fixes on the same branch and pushes, §97.2) and `merge_pr` — **always** a phone
  approval per the mode's ask list (§25.22: Classic always, Semi-auto into the default branch, Full-auto never), never «for the session»; the card shows the PR title,
  the branch, the checks and the changed files. The model cannot approve it.
- «Mergia» in the app and the dashboard: brain-assist `POST /v1/code/sessions/{id}/merge {method?}` → fresh
  status → `409 code.merge_not_ready` with the blockers, else a phone approval (kind `code`, action `merge`)
  pinned to the head sha. On «Approva»: runner `POST /sessions/{id}/merge {method, expected_sha, by,
  approval_id}` re-checks everything (a head that moved → 409), merges (`CODE_MERGE_METHOD`, default
  `squash`, or the first method the repository allows), deletes the remote branch (a 404/422 is fine), and —
  the session must not be running — closes the session and removes its worktree with the safe cleanup of
  §86 (clean, merged by the `pr` proof, no `--force`). From the agent tool the worktree stays until the
  session is closed.
- Local folder (`merging.realign`): `git fetch` of the default branch through the same auth path as the
  push (explicit URL, one-process header, refused when the repo config could redirect it), then:
  clean → `merge --ff-only`; changes whose every path already has exactly that content in the merged branch
  → stash, fast-forward, drop the stash (popped back on failure); default branch not checked out →
  `update-ref` fast-forward only; anything else (different changes, local commits) → `not_touched` with the
  reason. Never `reset --hard`, `checkout -f`, `clean`.
- Audit: `<CODE_STATE_DIR>/merges.log` (JSON lines: session, PR, repo, method, sha, head, who, approval),
  the runner log and the brain-assist log line `code merge: session=… pr=… by=… sha=…`, the conversation
  message «PR #12 mergiata · cartella locale aggiornata». Deployment is never part of a merge.
- CI notification: after «Apri PR» brain-assist polls the runner every `CODE_PR_WATCH_INTERVAL_S` (60 s,
  min 10) for at most `CODE_PR_WATCH_MAX_S` (6 h) and pushes once per head: «PR #12: CI verde» (ready to
  merge, or what still blocks it) or «PR #12: CI rossa — Verifica fallita: tests». Restarted by `recover()`.
- Clients: header chip «PR #12 · CI 9/10 · in attesa | verde, pronta per il merge | rossa | unita» linking the
  PR, «Mergia» when `merge_ready`; Lavoro «Codice»: each open PR shows the CI of its head branch from the runs
  already read (`pull.ci`, no extra API call).
- Forgejo (2026-10-25, branch `feat/forgejo-pr-38`): same status shape, same safety (merge only when CI is
  green and the PR mergeable, **always** the phone, `merges.log`, the same realign rules). The credential:
  when origin is not on GitHub the runner asks brain-assist `POST /v1/code/internal/forge-token
  {session_id, remotes}` (runner bearer `CODE_RUNNER_TOKEN`, the session may be `finished`, not
  discarded/denied/deleted) → `{forge}` for the first Forgejo connection whose host matches a remote — the
  owner's own for a personal session, the SPACE's for a work session and only for the project's primary (§55,
  same rule as the push of PR #10) — held for that one call; none → `404 code.no_forge` → the runner answers
  `available: false, reason: not_supported` (also for any other forge). API v1: the PR by number, or by head
  branch (`GET /repos/{o}/{r}/pulls?state=open`, filtered on `head.ref`, then the recently updated closed
  ones); CI = the combined status of the head (`GET /repos/{o}/{r}/commits/{sha}/status`, where Forgejo
  Actions report; `warning` counts as passed; no check runs); `mergeable` → `mergeable_state` `clean` /
  `dirty` (blocker `conflicts`) / `draft` for a `WIP:` title; the merge first drops the `WIP:` prefix
  (`PATCH /pulls/{n}`), then `POST /repos/{o}/{r}/pulls/{n}/merge {Do: squash|merge|rebase, head_commit_id,
  delete_branch_after_merge: true}` (405 = not mergeable), allowed methods from `allow_squash_merge`,
  `allow_merge_commits`, `allow_rebase`; the branch delete fallback `DELETE /branches/{b}` takes a 404 as
  done. PR URLs `/pulls/N` are recognised. The CI watch of brain-assist needs no change (it polls the runner).

**`open_pr(title, body, draft=true)` — the agent's own PR.** A third forge tool (`eri.forge`, op `open`; `engine.FORGE_TOOLS`): the runner pushes the session branch (with the WIP fallback above), then opens the PR with the agent's title and description — draft on GitHub, `WIP:` title on Forgejo (`forges.open_pr(draft=…)`) — or, when a PR of the branch is already open, rewrites its title and body (`forges.update_pr`, PATCH; `draft=false` also marks a GitHub draft ready). Forge and credentials as for `pr_status` (`_session_forge`: GitHub App token / runner token, or the Forgejo connection brain-assist matches to the remotes). Title and body are privacy-checked before anything is pushed. Approval like the runner's push: the phone in Ask; none in Auto for a session branch that is not the default one (but the phone after a private read — the text could carry it, §83.2); none in Bypass; refused in Plan. The system prompt (`engine.FULL_ACCESS_NOTE`) tells the agent: commit with `git commit -m` and a clear conventional subject (a body when useful), publish with `git push`, open the PR with `open_pr(title, body)`; body = what changed / why / how tested / risks, in English unless the repository uses another language; never credentials.

### 97.5 «Approva per questa sessione»

An approval request the owner may extend to the rest of the session carries `remember: true`. Approving with
`remember: true` (app approval card; brain-assist `POST /v1/code/sessions/{id}/approvals/{rid}
{decision, nonce, remember}`; runner `{approved, remember}`) records a session rule `{tool, reason, path}`
(at most 20, in `session_rules`, persisted): later requests with exactly the same rule and path pass with a
timeline step «approved for this session». Rememberable: sandbox `package install`, `one-shot package
runner`, `inline interpreter code`, `network tool`, `network/package via python`, an MCP write per tool name,
and `host_write` per server folder (the parent folder of the target, not its subfolders). Never: push, PR,
merge, publish, forge CLI, deletes outside the workspace, destructive git, child agents, `host_exec`,
protected reads, anything under the exfiltration guard.

### 97.6 Configuration and tests

New knobs: code-runner `CODE_EXTEND_S` (3600), `CODE_EXTEND_LLM_CALLS` (150), `CODE_WARN_S` (300),
`CODE_WARN_LLM_CALLS` (10), `CODE_MERGE_METHOD` (`squash`); new defaults of `CODE_WALL_S` (2700),
`CODE_MAX_LLM_CALLS` (150), `CODE_AUTO_MAX_WALL_S` (10800), `CODE_AUTO_MAX_LLM_CALLS` (500). brain-assist
`CODE_PR_WATCH_INTERVAL_S` (60), `CODE_PR_WATCH_MAX_S` (21600).

Tests: code-runner `test_readonly.py` (host git rules, a real repo whose fsmonitor/pager must not run, a
blob never printed, `ss`/`ip`), `test_pr_auto.py` (fetch/push/install matrices, Auto in full access, the
exfiltration guard, session rules, «+1 h» and the warning, `merge_pr` asking in Auto/Bypass/Ask, merge
refused when not ready or moved, the app merge closing and cleaning, realign: clean, identical changes,
different changes, local commits, branch not checked out), `test_pr_merge_forges.py` (GitHub and Forgejo API helpers, the forge-token
helper), `test_pr_auto.py` (Forgejo merge from the app and the tool, `WIP:` unmarked, `not_supported`), `test_agent_commits.py` (commit grammar accepted/refused, the runner's real commit on the session branch with the agent's subject and `.uploads/` excluded, amend/`--no-verify`/`-c` refused, commit on another branch refused, Plan refused, privacy-guard on the message), `test_forges.py` (`open_pr(draft=False)`, `update_pr`);
brain-assist `test_code_pr_merge.py`, `test_github_app.py` (the forge-token endpoint: personal vs space connection); eri-pi `runner-gate.test.ts` (`open_pr` sends op `open`); dashboard `code-pr.test.mjs`; Android
`CodeModesTest` (decoding).

