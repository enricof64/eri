## 27. ERI Code — host access: the server as a workspace (2026-10-09, decision reversal)

**Decision (2026-10-09):** ERI Code must be able to operate the host (for example an
Unraid server) the way the assistant does directly: read server state,
edit server files, run commands, manage containers — from the phone/webapp, through the agent.
This extends (not removes) the 2026-10-08 sandbox decision: the sandbox stays isolated and
credential-free; the trusted side (code-runner) gains a gated host surface.

### 27.1 What changed
- **Working folder**: `<CODE_ROOT>/server` (top level of `CODE_ROOT`) appears in the
  ERI Code project picker (mobile and web) with no client changes. It holds `SERVER.md`
  (server map + workflow), `sync-host.sh`, and `host-compose/` (a synced copy of
  `/opt/compose/projects/`).
- **Host tools** (registered by the sandbox's `gate.ts` extension, `eri-pi/core/src/runner/gate.ts`):
  `host_ls`, `host_read`, `host_write`, `host_exec`. Each call travels back to the runner
  over the existing RPC extension-UI sub-protocol (`ctx.ui.input("eri.host", <json>)`),
  which the engine normalizes into a `host_request` event.
- **Execution** *(superseded 2026-10-11 by the `code-hostd` broker, §27.7; this layout is
  the legacy/dev mode)*: `code_runner/hostops.py` runs on the runner, which mounts the host
  root at `/host` and the REAL Docker socket at `/run/host-docker.sock` (env
  `CODE_HOST_DOCKER_HOST`). Commands run as `sh -c` with cwd under `/host`; the docker CLI
  inside `host_exec` uses the real socket (the proxy remains for sandbox management only —
  §25.1's principle still holds for the sandbox side: the sandbox never sees a socket).
- **Tiering** (enforced in `sessions._host`):
  - `host_ls` / `host_read`: instant, behind a read denylist (§27.4). Kept instant on
    purpose (owner's decision, multi-user audit 2026-10-11, finding 18): they exist only
    in the projects of `CODE_HOST_PROJECTS` (default `server`), and only an ERI Code
    session can call them, i.e. the owner (`CODE_OWNERS`) from an allowed client
    (`CODE_TOKEN_NAMES`, §25.10). No approval for reads; writes/exec still need one.
    What they return is NOT confined: it goes into the step timeline and the chat, i.e.
    the conversation store, brain-assist and the phone. The sandbox has no network egress
    and no web tool, so the model cannot ship it to a third party directly, but the
    timeline *is* a channel (to the owner's devices and storage). The denylist exists
    because of that channel.
  - `host_write` / `host_exec`: **phone approval first** — the same flow as a policy `ask`
    decision (brain-assist forwards `approval_pending` to the phone; one biometric tap,
    single use, 150 s timeout, fail-closed on timeout/abort). The card shows what will
    happen (§27.5).
- **Writes to `/dev`, `/proc`, `/sys`** are refused unconditionally (also when the path
  reaches them through a symlink).
- **Full root access through an APPROVED `host_write`/`host_exec` is intentional**: the
  owner runs root sessions on the server from ERI Code (whole filesystem incl. `/proc`,
  `/boot`, `/mnt`, the real Docker socket, any command). The hardening of 2026-10-10
  (§27.4–27.6) only touches the instant reads, the approval card and the exec
  environment; it does not narrow what an approved op can do.
- `host_*` pass the sandbox policy gate as allow (the gate stays for the sandbox tools;
  host gating lives in the host flow, where the runner can actually enforce it).

### 27.2 What did NOT change
- Sandbox confinement: `/work` only, internal network, uid 99, no credentials, no sockets.
- The proxy remains the runner's path to Docker for sandbox lifecycle (label-scoped).
- Approvals UI, step timeline, budgets, loop guard: untouched (host steps appear like any
  tool step; host approvals appear like any approval card).

### 27.3 Known limits
- `host_read` clips at ~60 KB (page with `offset`); `host_exec` output clips at 24 KB
  stdout / 6 KB stderr, timeout 120 s default (max 600 s).
- A prompt-injected model can read non-secret server files into chat (configs, compose),
  and from there into the conversation store and the phone. Mitigations: denylist (§27.4)
  + no network egress from the sandbox + the owner sees everything in the step timeline.
  Stronger tiering (approval for reads outside allowlisted trees) is a possible P3.
- Editing `/boot` from the sandbox directly is still impossible (bind forbidden); the
  pattern is: edit the copy in `host-compose/`, then `host_write`/`host_exec` applies it
  (approved). `host_exec` can also do it in one step.
- The denylist is a heuristic: a config file with an inline password that matches none
  of the patterns IS readable without approval.

### 27.4 Instant reads: symlink-safe denylist (2026-10-10)
- **Resolution inside the host root.** The sandbox's `/work` is a host folder, so the
  sandbox can plant `ln -s ../../appdata/litellm/.env innocuo.txt` there. `hostops._resolve`
  walks the requested path component by component with `lstat`: a relative link target
  continues from the link's directory, an **absolute target is re-rooted under the host
  root** (it means the server's `/`, not the runner container's), `..` at the root stays
  at the root (nothing escapes `/host`), max 40 links. The denylist applies to the
  requested path **and** the resolved one.
- **No follow at open time.** The resolved path is opened from a `/host` directory fd one
  component at a time with `O_NOFOLLOW` (`_walk_open`): a symlink swapped in after the
  check makes the op fail instead of being followed. `host_ls`, `host_read`, `host_write`
  and the `host_exec` cwd all go through the same resolution.
- **`/proc`, `/sys`, `/dev` are not readable/listable without approval**: Docker bind
  mounts are recursive, so `/host/proc/<pid>/environ` is every container's environment
  (all tokens) and `/host/proc/*/cmdline` every command line. An approved `host_exec` can
  still read them.
- **Platform profiles (old PR 378).** Host paths that only exist on one platform are not hard-coded: they
  live in `eri-pi/core/policy/platforms.json`, selected per service with `ERI_HOST_PLATFORM`
  (`generic` default, `unraid`; an unknown value selects `strict`, the union of every profile, so
  a typo never weakens a rule). An Unraid host runs with `ERI_HOST_PLATFORM=unraid`,
  whose rules are exactly the ones described in this section before the split. See
  docs/install/README.md.
- **The list** (`hostops.py`, `DENY_*`, case-insensitive, `deny_reason()` is the single
  check, covered by `code-runner/tests/test_hostops.py`):
  - trees: core `/proc`, `/sys`, `/dev`, plus the platform profile's trees (`generic`:
    `/etc/ssh`, `/etc/ssl/private`, `/var/lib/docker`; `unraid`: `/boot/config/ssh`,
    `/boot/config/ssl`);
  - any path component: `.ssh`, `secrets`, `.aws`, `.docker` (incl. its `config.json`),
    `.gnupg`, `.password-store`, `credentials`, `wireguard`;
  - file name: `.env*` (`.env`, `.env.local`, `.envrc`), `*.env`, `env_file`; containing
    `token` (e.g. `litellm-eri-token`, `test-token`), `secret`, `passw` (e.g. `smbpasswd`,
    `.htpasswd`), `credential`; suffixes `.pem .key .crt .p12 .pfx .gpg .kdbx .jks .keystore`;
    prefixes `id_rsa id_ed id_ecdsa id_dsa authorized_keys known_hosts`; exact `shadow`,
    `gshadow`, `master.passwd`, `.dockerenv`, `rclone.conf`, `.netrc`, `.git-credentials`,
    `.pgpass`, `acme.json`.
  - Side effect: source files named like `tokens.py` are not readable via `host_read`;
    read code through the sandbox's `/work`, or with an approved `host_exec`.

### 27.5 Approvals show what changes (2026-10-10)
- `hostops.approval_preview` builds the card; `sessions._host` puts it in the existing
  `approval_pending` fields (no app change): `reason` = one line (`write a file on the
  server: <path>` / `run a command on the server: <command>`), `args` = multi-line detail.
  brain-assist uses the first line of `args` for the short label and the whole `args` in
  the push body (`BigTextStyle`; brain-assist clips the stored body at 1000 chars).
- `host_write`: the path (plus `-> <resolved>` when a symlink redirects it), `+N -M lines`,
  then a compact unified diff vs the current content (1 line of context, at most 40 lines
  / ~700 chars, `(+N lines more)`); a new file shows its first lines; identical content
  says `no change`; binary or >2 MB current files show sizes only. **For denylisted paths
  the content is hidden** (sizes only), so an approval never puts a secret's current value
  on the phone or in the store.
- The resolved target is **pinned** at approval time (`_approved_target`, set by the runner;
  a value sent by the sandbox is dropped): if a symlink changes between approval and
  execution, the write is refused instead of landing elsewhere.
- `host_exec`: the whole command (up to 600 chars) plus the cwd.

### 27.6 Exec environment, mounts (2026-10-10, revised 2026-10-11)
- `host_exec` gets a minimal environment — `PATH`, `HOME=/root`, `LANG`, `TERM`,
  `DOCKER_HOST` (the real socket) — instead of the caller's `os.environ` (which holds the
  runner token and other settings). The docker CLI and a normal root shell keep working.
  A timed-out command is killed with its whole process group (`start_new_session` +
  `killpg`), so `cmd &` children and `docker logs -f` do not outlive the timeout.
- **Never change the mount propagation of the host's `/`.** An earlier revision of this
  section recommended `- /:/host:rslave` so that host unmounts propagate into the runner.
  Docker only accepts `rslave`/`rshared` when the source mount is itself shared or slave;
  on a stock Unraid installation `/` (rootfs) is `private`, so `code-runner` would not
  start. The obvious workaround, `mount --make-rshared /` in the Unraid boot script, is
  dangerous: with the whole root tree shared, starting Docker can make the host lose `/proc`
  (and with it Unraid's management API and the licence check), and the machine can hang on
  boot with the array started. The compose therefore went back to `- /:/host` (`rprivate`).
- Why `- /:/host` (`rprivate`) is still wrong, and why §27.7 removes it: the runner's mount
  namespace keeps its own copy of every host mount that existed at start (on Unraid:
  `/mnt/disk*`, `/mnt/cache`, `/mnt/user` and other mounts, `/var/lib/docker` and the overlay
  of every running container), which can keep them busy and block the array stop; the runner
  also had the real Docker socket, i.e. root, permanently, whatever the approvals said. On a
  typical Unraid host (`findmnt -o TARGET,PROPAGATION`) `/`, `/boot`, `/usr`, `/proc`, `/sys`,
  `/dev`, `/run` are `private`; `/mnt` and everything below it and `/var/lib/docker` are
  `shared`.
- On Unraid, `/mnt/user` is a FUSE `shfs` mount: avoid it in host commands and paths (part of
  the `unraid` profile's tool hints); heavy parallel I/O on `/mnt/user` can stall the host.
  Use `/mnt/cache/...` paths instead.

### 27.7 Host broker `code-hostd` (2026-10-11)

**Goal (owner):** from ERI Code (and, through it, the ERI Brain / ERI Chat apps) a
*project* in which the agent works ON the server the way Claude Code does over SSH —
"restart this container", "show me the logs", "why is X offline" — with root, but only
in that project, only on explicit request, and every mutating step approved on the phone.

**Alternatives evaluated**

| Option | Pros | Cons |
|---|---|---|
| A. `- /:/host` in the runner (status quo, `rprivate`) | already works | private copies of every host mount (array stop can block); runner holds the real Docker socket = root at all times; commands run in the runner's namespaces (container network, `/host/...` paths): "why is X offline" is answered from the wrong network |
| B. `- /:/host:rslave` / `rshared` on `/` | unmounts propagate | impossible without making `/` shared, which can hang the host on boot. Rejected forever |
| C. Narrow binds: `/mnt:/host/mnt:rslave` (allowed: `/mnt` is shared), `/boot`, `/etc`, `/var/log` with `bind.recursive: disabled` | no propagation change on `/`; `/mnt` unmounts propagate | partial, inconsistent view of the host (`/usr`, `/run`, `/proc` missing); commands still in the container's namespaces; still needs the real Docker socket in the runner; FUSE `/mnt/user` still inside the runner; every new need = a compose change |
| D. SSH from the runner to the host, dedicated key + forced command / allowlist | no privileged container; real host context | a root-capable private key inside the runner; sshd config and the forced-command script live on the flash (`/boot/config/ssh`, outside the repo, outside CI); network path container→host; an allowlist cannot express "any approved command" without becoming a shell |
| **E. `code-hostd`: tiny broker container, `pid: host` + `privileged`, NO bind of `/`, files via `/proc/1/root`, commands via `nsenter -t 1`; the runner talks to it over a unix socket** | runner loses `/host` and the real socket; nothing of `/mnt` is pinned (the broker sees the host through PID 1's own mount namespace); commands run exactly like an SSH root shell (host network, host `docker`, real paths); one choke point with an audit log; same image as the runner (versioned by CI); kill switch = `docker stop code-hostd` | a privileged container exists (but with `network_mode: none`, read-only root, no volumes except its socket, ~200 lines of code); still root-equivalent for whoever controls the runner (as before, minus the always-on socket) |

**Choice: E.** It fixes both the propagation/array-stop problem and the "runner is root
all the time" problem, needs no change to `/boot/config/go`, and makes host commands
behave like the owner's SSH sessions.

**How it works**
- `code-hostd` = the code-runner image with `python -m code_runner.hostd`
  (`code_runner/hostd.py`). Env: `CODE_SERVER_ROOT=/proc/1/root`,
  `CODE_HOST_EXEC=nsenter`, `CODE_HOSTD_SOCKET=/run/code-hostd/hostd.sock`.
  It runs the unchanged `hostops` logic (§27.4 symlink-safe denylist, §27.5 preview and
  pinned target): `/proc/1/root` is the host's `/` *in the host's mount namespace* (an
  `openat` walk from it crosses the host's real mounts; the broker's own mount table
  has zero `/mnt` entries — verified on the reference server).
- `host_exec` runs `nsenter --target 1 --mount --uts --ipc --net --pid -- /bin/sh -c
  'cd -- "$1" || exit 125; shift; exec /bin/sh -c "$1"' sh <cwd> <command>`: cwd and
  command are positional arguments, never interpolated. Real paths (`/etc/hosts`,
  `/srv/...`), host network, `DOCKER_HOST=unix:///var/run/docker.sock`.
  The result header says `on the server (host namespaces, real paths)`.
- Wire protocol: one JSON request per unix-socket connection (`ping` / `preview` /
  `execute`, plus `meta {session, project, approval}`), one JSON answer. Socket `0600`
  root, on a named volume mounted only into `code-runner` and `code-hostd`. At most 4
  ops in parallel (no I/O storms on the array).
- Defence in depth: `execute` of `write`/`exec` without `meta.approval` (the phone
  approval request id) is refused by the broker. Every request is one JSON line on the
  broker's stdout — `docker logs code-hostd` is the audit trail (op, path or command, cwd,
  session, project, approval id, exit/ok, duration; never a write's content).
- Runner (`sessions._host`): `CODE_HOSTD_SOCKET` set → everything (reads, preview,
  execute) goes to the broker; broker unreachable → the tool fails closed **before** any
  approval card is sent. Unset → legacy in-process mode (§27.1, needs `/:/host`).
- **Project gate** *(extended 2026-10-25 by §27.9: every other session can turn them on with a
  phone approval)*: host tools exist only in the top-level projects listed in
  `CODE_HOST_PROJECTS` (default `server`, `*` = all, empty = none). Other sessions do
  not even get the `host_*` tools in the engine's `--tools` list, and a `host_request`
  from them is refused by the runner. A session on an ordinary repo that reads untrusted
  text (issues, READMEs, a mail or WhatsApp message pasted in a prompt) cannot ask for
  a root command at all; the owner opens the `server` project when he wants to work on
  the server — that *is* the explicit request.
- Bug fixed on the way: `hostops` read its server root from `CODE_HOST_ROOT`, the same
  variable `config.host_root` uses for the projects dir on the Docker host. It is now
  `CODE_SERVER_ROOT` (production never set either, so no behaviour change).

**Security notes**
- Prompt injection: instant reads stay instant (denylist, §27.4) because "show me the
  logs" must be fast; they are now possible only in the `server` project. Mutations need
  the phone tap, the card shows the whole command / the diff (§27.5). Approve only what
  you would type yourself; a command you do not understand = deny.
- The trust boundary is unchanged in kind: whoever controls the runner (its API token,
  a runner RCE) can drive the broker. What changed: no permanent `/host` + real Docker
  socket in the runner, one audited choke point, and an off switch.
- Kill switch: `docker stop code-hostd` disables every host tool immediately (they fail
  closed with "code-hostd is not running"). `restart: unless-stopped` keeps it stopped
  across reboots once stopped by hand.

**Reliability**
- Array stop / reboot (on the reference Unraid installation): no private mount copies. A command
  running at that moment holds its cwd/files like any host process; the host stops Docker (and
  with it the broker and its children, which live in the broker's cgroup) before unmounting the
  array (Docker's own data lives on the array).
- `docker restart code-hostd` / recreating it from a `host_exec` kills the command that
  asked for it (it runs in the broker's cgroup): do that from SSH, not from ERI Code.
- On Unraid, a process stuck in `D` state on the FUSE `/mnt/user`
  cannot be killed by the timeout either: same rule as above, use `/mnt/cache` paths instead
  (part of the `unraid` profile's tool hints).

**Deployed compose (the operator applies it to the stack's `docker-compose.yml`)**

```yaml
  code-hostd:
    image: ghcr.io/enricof64/eri/code-runner:sha-<main>   # same tag as code-runner
    container_name: code-hostd
    restart: unless-stopped
    command: ["python", "-m", "code_runner.hostd"]
    network_mode: none
    pid: host
    privileged: true            # root shell on the host via nsenter: needs every capability
    read_only: true
    tmpfs: [/tmp]
    mem_limit: 1g               # also caps the commands it runs (same cgroup)
    environment:
      CODE_SERVER_ROOT: /proc/1/root
      CODE_HOST_EXEC: nsenter
      CODE_HOSTD_SOCKET: /run/code-hostd/hostd.sock
    volumes:
      - code-hostd-sock:/run/code-hostd
    # NO "/:/host", NO docker.sock, NO propagation flags.

  code-runner:
    # ... unchanged, plus:
    environment:
      CODE_HOSTD_SOCKET: /run/code-hostd/hostd.sock
      CODE_HOST_PROJECTS: server
    volumes:
      # REMOVE  - /:/host
      # REMOVE  - /var/run/docker.sock:/run/host-docker.sock
      - code-hostd-sock:/run/code-hostd

volumes:
  code-hostd-sock:
```

On Unraid, `/boot/config/go`: nothing to add. The commented
`mount --make-rshared /` line may be deleted altogether; never re-enable it.

**Future (not implemented — design notes only)**
- *A fourth, isolated app for the Pi agent.* It should be a client of the same runner
  API and the same `server` project, not a second path to the host: a separate app
  token (scoped to `server` sessions only, revocable), approvals still on the owner's
  phone (not in the Pi app itself, so a lost/compromised Pi client cannot self-approve),
  and nothing new in `code-hostd`. If it needs a "read-only operator" profile, add it as
  a runner-side tier (e.g. `host_exec` with an allowlist of read-only commands that skip
  the tap), never as broker privileges.
- *Claude Code (subscription) from ERI Chat.* The subscription is an interactive,
  per-user login: running `claude` headless on the server with the owner's OAuth
  credentials and exposing it through ERI Chat must respect the plan's terms (personal,
  interactive use) — verify before building. Technically it would be another engine
  behind the runner (like Pi, §25), sandboxed the same way (`/work` only, no sockets), with
  its credentials mounted only into its sandbox and egress limited to Anthropic's API.
  Host access would stay exactly the §27.7 path: Claude Code would call the runner's
  `host_*` tools (e.g. via an MCP server provided by the runner), never get SSH keys,
  the Docker socket or `code-hostd`'s socket itself.

### 27.8 Read-only commands without the tap; protected reads by approval (2026-10-15, branch `feat/code-approval-modes`)

Owner feedback: a read-only investigation on the server (`grep -niE … Caddyfile`, `ls -1 …`, `find …`, `echo`)
asked six approvals. Now `host_exec` runs at once **when the command provably only reads**, in every permission
mode (§25.17); everything else asks as before.

- **Classifier** (`code_runner/readonly.py`, no dependency: bashlex is GPL and parses more than we allow). A
  strict tokenizer of a POSIX shell subset: words, quotes, `;` `&&` `||` `|` newlines, redirections only to
  `/dev/null` and fd dups (`2>&1`). **Ask** on anything else: `$(…)`, backticks, `$VAR`/`${…}`, `$'…'`,
  `<(…)`/`>(…)`, here-docs/strings, `( )`/`{ }`, brace expansion, `&`, `>`/`>>`/`>|`/`&>` to a file, `<>`, a
  variable assignment (`PATH=… ls`), a program given by path (`./ls`), any program outside the allowlist (`sh`,
  `bash`, `eval`, `xargs`, `sudo`, `tee`, `env`, `curl`, `python`…), an unparseable command.
- **Allowlist**: `ls stat file find du df wc pwd uptime which whoami id uname free date ps echo printf basename
  dirname realpath readlink cd cat head tail grep egrep fgrep rg sort uniq cut tr nl column awk sed jq`, plus on
  the host `docker ps|inspect|logs|images|stats --no-stream|version`, `docker container ls|inspect|logs`, `docker
  image ls|inspect`, `docker network ls|inspect`, `docker volume ls`, `docker compose ps`, `docker compose config
  --services|--volumes|--images|--profiles`, `systemctl status|is-*|list-*`, `journalctl` (read). Per program,
  the writing/executing options ask: `find -exec|-execdir|-ok|-delete|-fprint*|-fls`, `sed -i`/`-f` and any sed
  command but `p d q l = n N g G h H x z s y {}` (s flags `g p i I m M` and digits: no `w`/`e`), `awk` programs
  with `system`, `getline`, `|`, `<`, `>`, `@`, `close`, `fflush` (and `-f`), `sort -o|-T|--compress-program`,
  `uniq IN OUT`, `date -s`/an operand, `tail -f`, `file -C`, `rg --pre|-z|-L|--hostname-bin`, `docker logs -f`,
  `git -c|--output|--ext-diff`. GNU long options may be abbreviated: every prefix of a forbidden option asks.
  An unquoted glob asks for programs whose arguments could become options or scripts (`find * …`).
- **Host-only rules** (what an auto-approved read prints goes to the conversation and to the model's provider):
  every word goes through the `host_read` secrets denylist (§27.4), so `cat …/.env`, `grep -r password /etc`,
  `find / -name '*.key'` ask; programs that print contents may not use a glob, `..`, a path or a working
  directory inside a sandbox-writable tree (`CODE_ROOT`, the runner state, also through the other views of the
  same share defined by the platform profile (`unraid`: `/mnt/<pool>/<share>/…`): planted symlinks), nor read
  after a relative `cd`; `grep -R` and `rg -L` ask; recursive searches (`grep -r`, `rg`) get the denylist
  **appended** as `--exclude=…`/`--exclude-dir=…`/`--glob=!…` (last match wins, so they go after the agent's own
  `--include`; `--` asks); walks from `/` (core) or from a whole pool of the platform profile (`unraid`: `/mnt`,
  `/mnt/user`, `/mnt/diskN`, `/mnt/cache`, `/mnt/*pool`) ask (FUSE I/O froze the server twice on the reference
  installation); `git` is never auto-approved on the host (a repository's config runs commands on read verbs:
  `core.fsmonitor`, pagers, diff drivers, and the sandbox can write the config of its `new`/`direct` workspaces);
  `docker inspect` needs a `--format` that cannot print `.Config.Env` (no `env`, no bare `.`/`$`/`.Config`);
  `docker compose config` only with the name-only flags (it otherwise prints the interpolated `.env`); no `curl`
  (a GET to a host web UI, e.g. Unraid's, can change state). Known, accepted: `ps aux` shows command lines (the
  owner asked for `ps`; `ps e` asks), `docker logs` shows what apps log.
- **Audit**: an auto-approved command emits `approval_resolved {auto: true, readonly: true}` and `step {kind:
  auto_approved, name, args (as the agent wrote it), text: "read-only", readonly: true, note?: "secrets
  excluded"}`; the clients show «auto (sola lettura): …». It reaches code-hostd with approval id
  `auto:readonly:<id>`; **the broker classifies the command again** (without the runner's untrusted-tree list)
  and refuses anything that is not read-only, so a runner bug cannot become an unapproved write; an `auto:` id
  never lifts the read denylist. `docker logs code-hostd` shows these ids.
- **Sandbox**: the same classifier (sandbox flavour: git reads, `openspec` reads, `fd`, `tree`, `diff` allowed;
  no docker) turns a policy `ask` into allow for a read-only command, and is now the read-only test of the
  OpenSpec planning phases too (`modes.readonly_command`).
- **Protected reads**: `host_read`/`host_ls` of a denylisted path no longer just fails: it asks («read a protected
  file on the server: <path>»; the card names the path and says the content will be shown in the chat, never the
  content), and the approved call carries the approval id, which lets hostops skip the denylist for that one read
  (`hostops.execute(req, approved=True)`; code-hostd lifts it only for a real approval id). In every mode.
- **Also fixed**: `git clean -fd` (flags after `f`) matched no rule and ran without asking.
- **Deploy**: code-runner and code-hostd (same image) together.

### 27.9 Server tools in every session, turned on by a phone approval (2026-10-25, branch `fix/code-runner-33-31-34`)

Owner decision (ticket #31): the server tools are available in **every** ERI Code session, not only
in the `server` project, but OFF until the owner turns them on for that session.

- **Off by default.** Outside `CODE_HOST_PROJECTS` (unchanged: those sessions keep the host tools
  as before, `host_access.state: always`) the model does not see `host_ls`/`host_read`/
  `host_write`/`host_exec`. It sees one tool instead, `enable_host_tools(reason)`.
- **Turning them on** needs a phone approval, always (Ask, Auto and Plan alike; never with Bypass):
  - the agent calls `enable_host_tools` → `approval_pending {tool: enable_host_tools, reason:
    "ERI Code on <project> asks for access to the server: <reason>", args}`; the card says the
    access is per session, revocable, and that the agent may have read untrusted text;
  - or the person taps «Accesso al server…» in the app → `POST /v1/code/sessions/{id}/host-access
    {enable: true, reason?}`: brain-assist checks with the runner (`dry_run`), then creates a
    session-level phone approval (`action: host_access`); its «Approva» calls the runner with the
    approval id.
  The model cannot approve: the grant is only written by the runner when the phone approval
  resolves (`grant_host` refuses an empty approval id). After two refusals the agent may not ask
  again in that session.
- **Grant**: `meta.host_grant {until, by, via: agent|app, request_id, at}`, valid
  `CODE_HOST_GRANT_HOURS` (default 8, 0.25–72). It applies to the running prompt at once (the
  gate activates the tools with `pi.setActiveTools`, only the four host tool names) and to the
  next ones (`--tools`). **Revoke**: `{enable: false}` (no approval), the app's «Revoca»; every
  later host call is refused. Expiry works the same way.
- **Inside an enabled session** nothing changes from §27.4–§27.8: reads are instant (denylist),
  provably read-only commands auto-run, every write and every other command asks on the phone **in
  every mode, Auto included**.
- **Who**: personal space — the session's owner (restricted to `CODE_HOST_OWNERS` when it is set);
  work space — the person driving the session, only when they are an owner/admin of the space AND in
  `CODE_HOST_OWNERS` (empty: `CODE_FULL_ACCESS_OWNER` with full access on, else nobody), §143. Otherwise
  `host_access.state: unavailable` with `why`, and the runner answers 403 `host.forbidden`.
  `CODE_HOST_ON_REQUEST=0` turns the feature off.
- **Audit, fail closed**: every grant and revoke is one JSON line in
  `<CODE_STATE_DIR>/host-access.jsonl` (session, project, owner, space, by, via, approval id,
  until, reason), flushed and fsynced; a grant that cannot be written is refused. code-hostd's
  own audit (§27.7) is unchanged.
- **Server rules enforced in `hostops`** (so by code-hostd too):
  - `host_write` writes in place (`O_TRUNC` on the same inode, never temp file + rename): a file
    bind-mounted alone into a container keeps the old inode after a rename;
  - before writing a compose file (`docker-compose*.yml`, `compose*.yaml`) the current content is
    copied to `<file>.bak-YYYYMMDD-HHMMSS` (UTC, mode 0600, `-1`… if taken); no backup = no write;
    the card says a backup is made;
  - `docker … prune`, `mount`, `umount`, `losetup` are refused outright, with no approval card (a
    guard rail against mistakes and injected instructions, not a sandbox).
- **API**: runner `POST /sessions/{id}/host-access {enable, by, approval_id?, reason?, dry_run?}`;
  session fields `host_tools` (now also true with a grant) and `host_access {state:
  always|on|off|unavailable, until?, by?, why?}`; event `host_access {state, until?, by?}`.

### 27.10 `!<command>`: the owner's own keystroke skips the phone wait (2026-11-12, branch `feat/code-bang-command`)

Owner decision (2026-11-12): a message typed by the owner that starts with `!` runs the rest of
it on the server at once — identical in spirit to Claude Code's own `!` convention — instead of
going through the agent/model turn at all.

- **Trust boundary, stated plainly.** `!` does not create a new capability and does not widen
  anything `host_exec` could already do. The owner already has unsupervised root on this same
  server over SSH/Termux; `!` is that same trust level reached from a more convenient client, so
  the keystroke itself — typed by an already-authenticated OWNER, never by the model, never
  content from a quoted/forwarded message or another participant — IS the authorization. What it
  skips is narrow and specific: the ONE thing `_host`'s `op == "exec"` branch normally blocks on,
  `_ask_owner`'s phone-approval wait. Everything else `host_exec` already enforces still applies
  unchanged:
  - the session needs the server tools ON (`host_allowed`) exactly as `host_exec` does — a session
    with them off refuses `!` the same way it refuses the tool, with the same hint
    (`enable_host_tools`); §27.9's capability gate is not bypassed, only its per-call approval;
  - the hard refusals (`hostops.forbidden_reason`: `docker … prune`, `mount`, `umount`, `losetup`)
    still refuse it outright — those are sandboxing, not approval, and `!` is explicitly not a way
    around them;
  - the SAME execution path (`_host_call`, so the same `code-hostd` broker and real host
    namespaces, §27.7) and the SAME audit shape as every other host action: an
    `approval_resolved`/`step` pair (§27.1's audit trail), with `note: "owner_direct"` so a reader
    can always tell a `!` run apart from a read-only auto-approval (§27.8) or a genuine phone tap.
    code-hostd's own re-check (`hostd.handle`) is also unchanged: the request carries a bare
    request id, exactly like a real phone approval's `rid` and unlike the `auto:`/`semiauto:`/
    `fullauto:` prefixes — those exist so the broker can re-verify a classification the RUNNER made
    on the AGENT's behalf; here a human already authorized this exact command by typing it, which
    is precisely what a phone tap also certifies, so the broker trusts it exactly as much, no more.
- **Owner only, personal space only — never a work space (SPEC §55, §143), not even for the
  space's own owner/admin driving the session.** This is the one place `!` is NOT a straight
  reuse of `host_exec`'s own rules: §27.9 lets a work-space owner/admin turn the server tools on
  and then use `host_exec` through the normal phone-approval flow; `!` skips that flow, and the
  owner's instruction was that skipping it is the account owner's alone. Enforced three times,
  independently, each layer trusting only what it itself can verify:
  1. **Web/app** (`POST /v1/code/sessions/{id}/direct-exec {command}`, `brain-assist/assist/code/routes.py`):
     `require_owner(p)`, not `require_code(p)` — `require_code`'s other branch admits a work-space
     member (an owner/admin of the SPACE, or anyone with the `code` flag); calling `require_owner`
     directly skips that branch on purpose. An explicit `getattr(p, "space", None) is not None`
     check runs even before that, so the refusal does not depend on `require_owner` continuing to
     reject a space principal's `user_id` (the space's own scope id, a different namespace from
     `CODE_OWNERS`) by coincidence. `owned(sid, p)` then proves this exact session is really theirs,
     and a `space_id` on the row is refused again regardless.
  2. **`assist/code/service.py`'s `request_direct_exec`**: re-asserts the same `space_id` facts one
     layer down, rather than trust the route above forever keeps doing so.
  3. **code-runner's `Manager.direct_exec`** (`code_runner/sessions.py`): has no `Principal` of its
     own, so it cannot tell an owner from a space member by itself — but it DOES know its own
     `Session.owner` and `Session.meta["space_id"]`, and checks both: the asserted `by` must equal
     `sess.owner` (case-insensitive), and a `space_id` on the session refuses it outright. A bug or
     a compromise of brain-assist's own check does not, by itself, unlock this at the runner.
- **CLI.** No new interception was built: Pi (the agent framework `eri-pi`/`eri` is built on)
  already recognizes a composer message starting with `!` as its own, native `user_bash` event —
  run locally, outside the tool-call loop, before anything reaches an LLM — which is exactly the
  CLI-side half of this feature already. `eri-pi/core/src/runner/gate.ts`'s `host_exec` (used by
  the DOCKER SANDBOX of a remote ERI Code session, not by the local `eri` CLI) is a different tool
  on a different trust boundary and was not touched. There is no server-side owner/space check to
  add on the CLI side: `eri` is a local, single-operator terminal session with no multi-tenancy at
  all (the Code sessions' `space_id`/Principal model is a brain-assist/web-and-app concept the
  local CLI never goes through), so Pi's own native `!` already matches this section's trust
  boundary — the authenticated terminal operator's own keystroke, nothing else, no approval to skip
  because there was never a phone push to begin with (the operator IS sitting at the keyboard).
- **Web/app composer.** `mem0-dashboard/js/chat/code-ui.js`'s `send()` — the one internal choke
  point both the Code page's own composer and the unified chat's `.chat-input` funnel into (SPEC
  §91) — recognizes a leading `!` in the literal, just-submitted textarea value (`code.js`'s
  `directExecCommand`) and calls the new endpoint instead of `/message`; `directExecAllowed`
  (`!session.space_id`) is a client-side courtesy refusal only, never the real check. Both paths
  only ever hand `send()` a synchronous form-submit/Enter-keypress value — never a quoted message,
  model output or anything replayed from history.
- **API**: runner `POST /sessions/{id}/direct-exec {command, by}` (re-checks `by` itself, see
  above); brain-assist `POST /v1/code/sessions/{id}/direct-exec {command}` (`by` is never a client
  field — it is the real Principal's own `user_id`). Error codes: `code.direct_exec_space` (work
  space, on either side of the boundary above), `code.direct_exec_owner` (the asserted `by` does
  not match the session's own owner — reachable in practice only if brain-assist's own check were
  ever wrong, which is the point of checking twice), `code.direct_exec_host_off` (§27.9's gate is
  off), `code.direct_exec_forbidden` (`hostops.forbidden_reason`, message shown verbatim).

