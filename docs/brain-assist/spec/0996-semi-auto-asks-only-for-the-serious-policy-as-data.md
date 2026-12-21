## 996. ERI Code Semi-auto asks only for what is serious; the approval policy is data (2026-12-21, branch `feat/code-semiauto-policy`)

**Why.** The owner used Semi-auto on the server and it asked far more than a mode named «semi-auto» should. The last long session: 73 approvals resolved, 21 asked on the phone (all `host_exec`), and the approval rate limit (6 per 10 minutes) then stopped the session. Nearly all the 21 were **reads** the read-only classifier did not recognise: compound commands over a secrets-looking file name, `python3 -c` that opens a database without `mode=ro`, `set -a; . .env; set +a; curl …`, `docker exec … sh -c "ls …"`. One deserved a tap: the POST that creates a user.

### 996.1 The rule

- **Reading, searching and inspecting never ask in Semi-auto** (read, grep, ls, git log/diff/status, logs, read-only commands, also outside the worktree). Reads are not a category: the runner never decides them, and the categories that are only reads or the session's own work cannot be raised to `ask` there.
- **What is undoable in the session's own worktree does not ask**: edits, tests, builds, local git, and now removing files inside it (`rm`, `find -delete`): `workspace.snapshot` first (a commit of the worktree under `refs/eri/snapshots`), `host_own_rewrite` judges the command (every operand inside the cwd after symlinks; never `.git`, never the worktree itself, no `.*`/`*` at its top). code-hostd judges it again with `semiauto:ownrw:<id>` and the signed cwd. Not covered by the snapshot, said plainly: files git ignores (build output, caches) and anything outside the worktree (hence the rule). git on the session's repository stays on `git_reset_session` (the host refuses it, `host_git_workaround`).
- **What is serious or cannot be taken back asks**, as before and now also: a command that writes a file outside the worktree and /tmp (`sed -i`, `tee`, `>`, `chmod`: `host_file_write`), data sent out or published or installed machine-wide (`curl -X POST`, `scp`, `npm publish`, `docker push`, `pip install` outside a venv, `gh pr merge`, a GET to a host that is not the LAN, a registry or a forge: `host_net_write`), what runs INSIDE a container (`docker exec app sh -c 'kill 1'` is a service stop, on a protected container a `dependency`), and MCP writes to personal data (`mcp_write`; the coding MCP is `mcp_code_write` and stays free).
- **Kernel files that only describe the machine** (`/proc/meminfo`, `cpuinfo`, `loadavg`…) are readable (`hostops.read_deny_reason`, the READ path only: a write to `/proc` stays protected; `environ`, `cmdline`, `mem`, `kcore`, `/proc/sys/*` stay protected).
- New in the read-only classifier (`readonly.py`, `pyreadonly.py`): `docker exec [-i] [-t] CTR CMD` and `docker exec CTR sh -c "…"` when the command inside is itself a plain read; `python3 -c` with `open("/abs/file")` (mode r) and `json.load`.
- **Secrets stay the one exception** (the denylist: `.env`, `*token*`, `*secret*`, `/proc/<pid>/environ`…): they keep their tap. To discuss with the owner: the alternative is to read them without a tap and **redact the values** in the output (the existing secret scan), so the model never sees them.

### 996.2 The policy is data

`approval_policy.py` (runner, pure) is the model: `(person, mode, category) → allow | ask | deny`. The system default is **derived from `asklist.py`** (nothing is written twice); the person's overrides sit on top and are clamped by:

| | |
|---|---|
| **floor** (nobody lowers) | `push_default`, `force_push`, `merge_default`, `delete_outside`, `host_destructive`, `host_boot`, `host_service`, `dependency`, `host_data`, `exfil_unknown`, `host_net_write`, `host_protected_read`; Full-auto `dependency` stays `deny` |
| **administrator only** (less strict than the default) | every `host_*` category and `dependency`: a family member cannot unlock the server's tools (they cannot even turn them on) |
| **a read never asks** | `local`, `net_read`, `forge_read`, `host_own`, `sandbox_local` cannot be raised to `ask` in Semi-auto / Full-auto |

brain-assist stores the person's record (`approval_policy_settings.py`, `GET/PUT /v1/app/settings/approvals`, from the person's own client only, validated, audited without content) and sends `meta.approval_policy` with every new session; the runner validates and clamps it again (`asklist.verdict` applies it, under the same context as `classic_params`: `_decide`, `_host`, `_forge`). code-hostd re-checks automatic approvals, and a `policy:<id>` approval (the person's own policy let it through) can never lift a floor category. `approval_policy_shipped.json` (brain-assist) is generated from the runner; a test fails when they differ.

**Rate cap per category.** The brain-assist approval window used to be one global brake (6 per 10 minutes). A request of ERI Code now carries its category (`payload.cat`); the cap counts that category only, the person may choose a step (6, 12, 24, 48) for the categories that are not in the floor, the dangerous ones keep 6, and the global hard cap (20) stays across all of them.

### 996.3 Not done here (next PR)

The editor zone in the web (shared Chat/Code/QuERI component, display-only controls in the apps, a write through the route above) and the suggestions from the history («allow it?»): only normalised patterns (tool + verb + class of target), never raw arguments, every promotion one tap of the owner. Authenticated reads with a credential from an env file (`set -a; . .env; set +a; curl -H "X: $KEY" …`) need code-hostd to parse the file itself and pass only the variables the command names (no shell sourcing); until then they ask.
