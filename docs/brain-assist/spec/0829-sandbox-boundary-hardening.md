## 829. ERI Code sandbox boundary: network identity, worktree trust, slow clients (2026-12-02, branch `sec-sandbox`)

Findings «V4-C2» of an external audit of `code-docker-proxy` and `code-runner`, each proved or
disproved with a failing test before the fix. Everything stays allowlist-structural: a field the
proxy does not know is denied unless empty.

### 829.1 Contract

**Network identity (code-docker-proxy, `rules.check_networking`).** `NetworkingConfig` may be
absent, `{}` or `{"EndpointsConfig": {}}` (what the real docker CLI sends for `--network <n>`:
recorded in `code-docker-proxy/tests/fixtures/recorded_create.json` from `sandbox.py` and
`pyexec.py`, never an alias). Any non-empty endpoint field is denied: `Aliases`, `DNSNames`,
`IPAMConfig`, `Links`, `MacAddress`, `DriverOpts`, addresses. Reason: every sandbox shares
`code-sandbox` with `code-egress` over plain HTTP; a sandbox answering to `code-egress` would
receive the other sandboxes' LLM requests and session tokens. Also denied (already, now tested):
`Dns*`, `ExtraHosts`, `Links`, `MacAddress`, `Sysctls`, `UTSMode`, any `NetworkMode` but the
configured networks or `none`; and `Hostname`/`Domainname` (no CLI default sends them). A
**container name is also its DNS name**: `POST /containers/create?name=` must start with
`DOCKER_PROXY_NAME_PREFIXES` (default `eri-code-,eri-py-,eri-maps-`, the three prefixes the runner
uses), so `code-egress` / `mem0-api` cannot be claimed by name.

**Start-time re-check (TOCTOU).** `check_bind_source` resolves with `realpath` at `create`; the
CLI creates, attaches, then starts. At `POST /containers/{id}/start` the proxy already inspects
the container for the label check; it now also re-runs `check_bind` on `HostConfig.Binds` and
`check_bind_source` on bind `Mounts` (real directory, no symlink on the path, below a bind root)
and refuses the start with 403. Verified against dockerd: inspect returns the Binds verbatim.
**Residual risk, not closable in the proxy:** dockerd resolves the source itself at start, a few
milliseconds after our inspect; a compromised runner that flips a directory/symlink in a tight
loop can still win that race with some probability. The window went from seconds to
milliseconds; only mounting from a path the runner cannot rewrite (a separate state root owned by
another uid, or a volume) would remove it. The runner is the only writer of the bind roots, so
this needs an already-compromised runner.

**Slow and malformed clients (server.py).** Head deadline `DOCKER_PROXY_HEAD_TIMEOUT` (10 s), body
deadline `…_BODY_TIMEOUT` (30 s), whole request up to the forward `…_REQUEST_TIMEOUT` (60 s), also
bounding the wait for a free slot (64 `sem` slots): 408 and the slot is freed. A bare LF/CR, NUL
or DEL anywhere in the head is 400 (a Go daemon accepts a bare LF as a line end, so
`X: a\nTransfer-Encoding: chunked` would otherwise become a second header upstream), at most 100
headers of 8 KiB, at most 4096 chunks and 32 trailers per body.

**tmpfs options.** Whitelisting the `Tmpfs` option string (`exec,suid,dev`, unbounded `size=`) is
done by PR `2bba6afe1` (`sec-hardening`) and deliberately NOT duplicated here; the options
`sandbox.py` sends (`rw,nosuid,nodev,size=1g`, `…,uid=,gid=,mode=0700`) are in its whitelist.

**Worktree admin dir (code-runner, `gitsafe`, `workspace.locate`).** The sandbox writes
`.git/worktrees/<n>` (rw bind, git needs HEAD/index there) and the worktree's `.git` pointer file.
Proved: a `.git` file redirected to a gitdir inside the workspace passed `worktree_admin_ok`
(it only read `commondir`) and the push guard scanned only the `worktree` scope, so the evil
`local` config's `core.sshCommand` ran in the runner on `git push` (`tests/test_worktree_trust.py`).
Now: (1) every runner git call on a worktree session names the repository from the runner's own
records (`--git-dir=<admin_dir> --work-tree=<path>` + `GIT_COMMON_DIR=<repo>/.git`), so neither
`.git` nor `commondir` is read at all (no check-then-use race); (2) `worktree_admin_ok` also
requires the `.git` file to name this admin dir, `commondir` to be the repo's `.git`, and no
symlinked `HEAD`/`commondir`/`config.worktree`, before commit, push, reset and every `git()`;
(3) path-based callers (`forks`, `paths`, `browse`, `maps`) go through `gitsafe.for_call`, which
refuses a `.git` symlink or a `.git` file pointing inside the workspace or at a non-genuine
admin dir (`UnsafeGitLayout`, an `OSError`); (4) `HARDENING` adds `core.sshCommand=ssh`,
`core.gitProxy=`, `protocol.ext.allow=never`, and `harden()` forces `GIT_CONFIG_NOSYSTEM=1` and
`GIT_CONFIG_GLOBAL=/dev/null`; the push guard also refuses `protocol.*`, `ssh.*`, `gpg.*`.
`layout_problem` is an allowlist: a `.git` file is followed only to a genuine admin dir or
`.git/modules/<n>` whose location AND repository lie outside the workspace folder (a complete fake
`.git/worktrees/x` + `config` inside `/work` is refused, as is any gitdir in the agent dir).
Residual: `<admin>/gitdir` (the back-pointer `git worktree prune/remove` reads) is not read by any
runner call on the session; a sandbox that tampers with it can make `git worktree prune` on the
repository drop the admin dir (denial of service, not code execution).
Not done: mounting the admin dir read-only (git writes HEAD, index and logs there) or file-level
read-only mounts of `commondir`/`gitdir` (the proxy accepts directory sources only); with (1) the
runner no longer depends on them.

### 829.2 Tests and what is verified

`code-docker-proxy/tests/test_sandbox_boundary.py` (recorded real-CLI payloads replayed through
`check_create`, alias/DNS/name denials, start re-check incl. a real directory-to-symlink swap and
through the wire, slow-loris, bare LF, caps), `code-runner/tests/test_worktree_trust.py`. Compose
check (names only, `docker-compose.code.yml`): `code-egress` is on `code-sandbox`, `code-maps`
and `default`, no explicit alias or `container_name`; the runner sends no alias.
