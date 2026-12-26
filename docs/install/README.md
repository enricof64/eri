# Install by platform

The install steps are the same everywhere: [Quickstart](quickstart.md). These
pages only add what differs per platform. No model endpoint of your own?
[Run the models on your machine](models.md) (`--with-models`, optional).

| Platform | Page | `ERI_HOST_PLATFORM` |
|---|---|---|
| Linux (any distribution) | [linux.md](linux.md) | `generic` (default) |
| macOS (Docker Desktop, OrbStack) | [macos.md](macos.md) | `generic` (default) |
| Unraid 7.x | [unraid.md](unraid.md) | `unraid` |

No git needed: [`get.sh`](quickstart.md#install-without-git) downloads a ~120 KB checksum-verified install bundle (stable by
default, `--channel dev` for the newest main).

Record your coding sessions (Claude Code, Codex, Pi, QuERI, ERI Code):
[code-session-capture.md](code-session-capture.md).

One set of images (multi-arch, amd64 and arm64) runs on every platform. What
differs is (a) a few host paths, which are variables in `.env`, and (b) the
host platform profile below.

## Host platform profile (`ERI_HOST_PLATFORM`)

The profile matters **only for ERI Code** (experimental, not in
`docker-compose.yml`): the services `code-runner`, `code-hostd` and
`code-docker-proxy`. `code-runner` passes it on to the sandboxes, where it
only changes the wording of the host tools. The core stack ignores it.

- Values: `generic` (used when the variable is unset or empty) and `unraid`.
- Effective rules = **core** rules (valid on any Linux or macOS host) + the
  rules the profile **adds**. No profile removes a core rule.
- **Unknown value** (a typo, an unsupported platform): the services use
  `strict`, i.e. core + every profile together, and print a warning. A
  mistake never gives fewer protections.
- The rules live in one file, [`apps/eri-cli/core/policy/platforms.json`](../../apps/eri-cli/core/policy/platforms.json),
  read by `code-runner`, `code-docker-proxy` and the runner gate; the images
  copy it in. If the file is missing the services refuse to start.

| Rule | Core | `generic` adds | `unraid` adds |
|---|---|---|---|
| Trees `host_ls` / `host_read` never read without approval (plus the name-based secrets denylist) | `/proc`, `/sys`, `/dev` | `/etc/ssh`, `/etc/ssl/private`, `/var/lib/docker` | `/boot/config/ssh`, `/boot/config/ssl`, `/boot/config/wireguard`, `/boot/config/plugins/dynamix.my.servers` |
| Roots a host-wide `find` / `du` / `grep -r` may not start from without approval | `/` | — | `/mnt`, `/mnt/user`, `/mnt/user0`, `/mnt/diskN`, `/mnt/cache`, `/mnt/<name>pool` |
| Workspace roots refused (`CODE_ROOT`, `CODE_FORKS_EXTRA_REPOS`) | `/` | — | `/mnt/user` |
| Host paths `code-docker-proxy` never bind-mounts | `/boot`, `/etc`, `/proc`, `/sys`, `/dev`, `/run`, `/var/run`, `/var/lib/docker`, `/root`, `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, any `*.sock` | — | `/mnt/user` |
| Share views: other paths of the same files | — | — | `/mnt/<pool>/x` = `/mnt/user/x`: the sandbox-writable trees are protected under every view |

**Adding a platform:** add a profile to `platforms.json`, add its cases to
`code-runner/tests/test_hostplatform.py`, write a page here and link it in the
table above.

To check the whole path as a new user on a clean machine, a maintainer pastes [test-da-zero.md](test-da-zero.md) into a fresh agent session.
