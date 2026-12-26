# ERI Code approval friction: what asks, how often, and what changed (SPEC §998.5)

Goal of the owner: **fewer questions, same floor.** Reads never ask (the only intended read-asks are the secrets denylist);
ordinary work inside the session's own worktree, venv and scratch must not ask either. This page has the measurement, the change,
and the defaults.

## 1. Measurement (counts and command classes only; no command text, no secrets)

Source: the per-session event logs the runner keeps (`state/sessions/<id>/events.jsonl`: `approval_pending` = a question reached
the phone, `approval_resolved` = the answer, `auto: true` = the runner answered by itself). 21 sessions are retained, 2026-10-09 to
2026-12-21. The retained logs end on 2026-12-21: **they predate option A (SPEC §998.2d) and the allowlist (#198)**, so they measure
the friction of the older classifier. What option A added is measured on the corpus (section 2), not on the log.

**All retained sessions (210 questions, 756 resolved).** Resolved: 547 answered by the runner (109 of them read-only commands),
158 tapped yes, 51 tapped no. Questions by tool: `host_exec` 139, sandbox `bash` 57, `enable_host_tools` 8, `host_write` 4, other 2.

| class of the command that asked | questions |
|---|---|
| sandbox, after a private read armed the guard: inline interpreter 28, network tool 11, git remote operation 10, package install 4, other 4 | 57 |
| server, inline interpreter / heredoc (`python3 -c`, `python3 - <<EOF`) | 27 |
| server, `docker exec` (the command inside not a plain read) | 22 |
| server, shell script or loop (`set -e; …`, `for …`) | 17 |
| server, `cd … && …` chain | 13 |
| server, a plain program or a `docker` verb the read-only classifier did not recognise (`grep`, `echo`, `ls`, `netstat`, `nvidia-smi`, `docker cp/ps/inspect/logs`, `crontab`, `sqlite3`, …) | 60 |
| `enable_host_tools` (turning the server tools on) | 8 |
| `host_write` (a file on the server) | 4 |
| other | 2 |

**The last long session (2026-12-21, the one SPEC §998 started from):** 73 resolved, 21 asked, all `host_exec`: 9 inline
interpreters / heredocs, 5 shell scripts or loops, 4 `grep`, 1 `ls`, 1 `docker exec`, 1 other. 52 were answered by the runner (20 of them read-only commands). Those were mostly reads the classifier did not recognise; SPEC §998.1 fixed that class.

## 2. The friction corpus (before / after)

`code-runner/tests/approval_friction_corpus.json` is the ordinary work of a coding session by class (69 commands: reads, the
session's own tests/build/lint, local git, own writes, copies, installs, cleanups, structured GETs; and the classes that MUST keep
asking: unclassified commands and the floor). `tests/test_approval_friction.py` runs it for an administrator and for a member in
Semi-auto and pins the numbers below.

| | before (main, with option A) | after |
|---|---|---|
| asks, administrator | **42** of 69 | **21** of 69 |
| asks, member | **39** of 69 | **21** of 69 |
| asks among the 48 ordinary commands | 21 (admin), 18 (member) | **0**, **0** |
| the 21 that still ask | | 8 unclassified (`bash script.sh`, `python3 script.py`, `make deploy`, `tar`, `wget`, `docker run`, `docker compose pull`, `./scripts/run.sh`) + 13 floor (push to main, `rm` outside, restart, `curl -X POST`, `pip install` machine-wide, `cp` out of the worktree, `/boot`, `printenv`, `cat .env`, `curl -o /etc/x`, `git -c`, `pip install --target /`) |

What asked before, by class (admin): copy/move 4 of 4, installs 5 of 5, `git fetch`/`pull` 3 of 6, gradle 3 of 14 tests/builds,
`docker compose logs/config -q` 2 of 9 reads, cleanup in the session scratch 1 of 3, structured `curl` GET 3 of 3 (an administrator
did not use the `curl_get` form; a member did).

## 3. What changed (SPEC §998.5)

The positive allowlist (`allowlist.py`, VERSION 2) gets the forms below, and an **administrator now uses the same forms** (the runner
and code-hostd re-judge them with the signed worktree root; before, only a member did). What no form recognises keeps the category
the classifier gave it, so nothing here lowers a floor category.

| form | what runs by itself |
|---|---|
| `own_move` | `cp` of plain files (`-p -v -n -u`; **no `-r`/`-R`/`-a`**: a tree copy writes through links the check cannot see, so it asks) and `mv` (`-v -n -u`, one root only: across the worktree and the scratch it falls back to a copy). Every operand inside the worktree or the session scratch after symlinks, no trailing `/`, and `dst/<name of each source>` is judged too (`cp` opens its destination through a link planted by the sandbox). An overwrite must be undoable: it runs as `host_own_rewrite` (snapshot first, no snapshot = refused); the snapshot is of the whole worktree and the risky summary calls it a cleanup |
| `git fetch` / `git pull --ff-only` | only from `origin` / `upstream` (never a URL, a path, a refspec with a colon), exact flags |
| installs | `npm ci`, `npm install`, `pnpm|yarn|bun install` with no package on the command line, exact flags (`--ignore-scripts`, `--frozen-lockfile`, …); `<venv>/bin/pip install` of the worktree's own `.venv`/`venv` with `-r FILE`, `name` or `name==x.y` (no `--target/--user/--prefix/--root`, index options, URL, path, `-e`) |
| build tools | `gradle` / `./gradlew` with exact flags and a task from a short list (`test`, `check`, `build`, `assemble*`, `compile*`, `lint*`, `clean`, `detekt`, `ktlintCheck`, `spotless*`); `cargo` (already) |
| scratch cleanup | `rm [flags] /abs/path…` inside `/tmp/eri-code/<session>` (absolute operands only), snapshot first |
| `docker compose logs`, `config -q` | read-only classifier (not `-f`, not an unknown flag; `config` without `-q`/`--services`… still prints interpolated secrets and asks) |

Still asks, by design: the floor (push/merge main, deletion outside, service restart or removal, production data, secrets, `/boot`,
data towards an unknown host, `host_net_write`) and every command no form recognises (a script, `bash x.sh`, `make deploy`, an
unknown tool, `wget`, `docker run`, `docker compose pull`, `pip install` outside the venv).

Not done: `wget` GET (it cannot be hardened the way `curl` is: no `-q`-like prefix that stops `~/.wgetrc`); `pip install` by an
unknown venv path; `npm install <package>`.

Accepted residual (the same as §998.4 residual 3, said again because the forms are wider now): a listed install or build executes
what the worktree says (a `package.json` script, a `build.gradle`, a pip requirements file, a git hook or config) **as root on the
server**, and the sandbox can write the worktree. `--ignore-scripts` is not forced; the form is as trusted as `make test` already was.

Adversarial corpus: `tests/allowlist_corpus.json` gained 262 commands that must ask (cwd tricks, `link` operands, `-t`/`-T`,
`--target-directory`, `curl -o`, `git -c`, `--upload-pack`, `GIT_SSH_COMMAND=`, refspecs, URLs, `pip --target/--user/--prefix/--root/-i`,
`-e`, `-r /etc/x`, `PIP_INDEX_URL=`, gradle `-p/-I/-D/-P/--init-script`, publish/install tasks, scratch of another session, `..` out of the
scratch) and 34 forms that must run. Every number that moved, moved the right way: commands that must ask 878 -> 1,132, forms that must run 61 -> 95 (7 old
"ask" entries are now forms; the other 254 new asks are new bypass attempts: planted links at `dst/<name>`, tree copies, trailing slashes, cross-root `mv`, refspecs, `pip --target/--user/…`, gradle `-p/-I/-D/-P`, …).

## 4. The policy is data: presets

The table `(person, mode, category) -> allow | ask | deny` was already data. Two named presets are now data on top of it
(`approval_policy.PRESETS`, shipped to brain-assist in `approval_policy_shipped.json`, exposed by `GET /v1/app/settings/approvals`
as `preset`, `presets`, `preset_default`; `PUT {preset}` chooses one; the person's own overrides still sit on top and are stored
against the preset, so "ask" over Quiet's "allow" is a kept choice):

* **`quiet`** (default for everyone) = the system defaults, nothing extra. In Semi-auto an administrator is asked for the floor, for
  a command no form recognises (`host_exec`, `host_unchecked`) and for three categories that are **not** on the floor but that
  the owner should decide: `host_move` (an overwrite in a service folder = production data), `host_file_write` (a write outside the
  worktree with no `.bak`: `authorized_keys`, `sudoers`, `sshd_config`), `mcp_write` (personal data). **Decision for the owner:** to make
  those silent too is one cell each in `approval_policy.QUIET_OVERRIDES`; it was NOT made by default because it lowers what is
  effectively production data and persistence.
* **`strict`**: Semi-auto and Full-auto ask like Classic for everything that is not a read or the session's own work (sandbox
  risky, push of a branch, host writes, MCP writes, …).

Clients only display and `PUT`; the web/Android editor is not part of this change.
