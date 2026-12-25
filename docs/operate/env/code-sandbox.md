[Index](README.md)

# ERI Code sandbox and attachment gate

These variables belong to two optional overlays. ERI Code (`code-runner`, `code-docker-proxy`, `code-egress`, `code-hostd`) is defined in `docker-compose.code.yml`; the attachment gate (`attachment-gate`, its restricted Docker proxy and ClamAV) lives behind the `attachments` profile of `docker-compose.yml`. Set the operator-facing ones in your `.env` file (see `.env.example`); most of the rest are set by the compose files and rarely need changing. Read [hardening](../hardening.md) first: the Docker proxy and `code-hostd` are the most security-sensitive parts of the deployment.

## code-runner

The runner starts the coding sandboxes through the restricted Docker proxy and talks to brain-assist over an internal network.

| Variable | Default | What it does |
|---|---|---|
| `CODE_RUNNER_PORT` | `8000` | TCP port the runner API listens on (all interfaces, inside the container). Compose does not set it and brain-assist reaches the runner by service name on the internal network, so leave it alone unless you also change the callers. |
| `CODE_EGRESS_PORT` | `8080` | Port the `code-egress` model proxy listens on (same image, `python -m code_runner.egress`). The runner is told to use `http://code-egress:8080/v1` through `CODE_EGRESS_URL`, so change both together. |
| `CODE_FILE_GID` | `1000` | Numeric group id the sandbox runs as and that owns files the runner creates in the project folders. Set it to the group of the host user who owns your projects. Compose reads it from `.env` with default `1000`. Pairs with `CODE_FILE_UID`. |
| `CODE_SANDBOX_CPUS` | `6` | CPU limit of each coding sandbox (decimal, as accepted by `docker run --cpus`). Compose passes the same value to the runner and, as `DOCKER_PROXY_MAX_CPUS`, to the proxy, so the proxy never refuses what the runner asks for. Pairs with `CODE_SANDBOX_MEM`. |
| `CODE_HOSTD_KEY` | unset: mutating host operations are refused | Shared signing key (hex, at least 32 bytes, for example the output of `openssl rand -hex 32`) used to sign the phone approval of host writes and host commands. Set the same value on `code-runner` and `code-hostd` and nowhere else. |
| `CODE_HOSTD_KEY_FILE` | unset | Alternative to `CODE_HOSTD_KEY`: path of a file holding the key. Read only when `CODE_HOSTD_KEY` is empty. The file must be a regular file, not a symlink, with no group or other permissions (mode 600). Otherwise the key counts as missing. |
| `CODE_HOST_READ_ROOTS` | unset: only the read denylist applies | Comma-separated absolute paths; set the same value on `code-runner` and `code-hostd` (hostd reads the files). When set, `host_read`, `host_ls` and read-only server commands may read only below these roots without the owner's approval; any other path (a file nobody has listed yet) asks. The denylist still applies inside the roots. |
| `CODE_HOST_OWNERS` | unset: only administrators and the full-access owner | Comma-separated list of people (case-insensitive) who may use the server's tools from ERI Code at all, whatever the project, grant or defaults say. Unset or empty does not mean everybody: only an administrator (decided by brain-assist from its own roles) or the full-access owner is allowed, and a session without a valid policy gets no server tools. Set it on `code-runner`. |
| `ERI_PY_WORK` | `/work` | Inside the Python sandbox: the working folder that holds `inputs/`. The runner sets it to `/work` for each launch; do not change it. |
| `ERI_PY_OUT` | `/tmp/eri-py` | Inside the Python sandbox: where generated figures and output files are written. Nothing in the runner sets it, so the default always applies; tests override it. |

`CODE_HOSTD_KEY` and `CODE_HOSTD_KEY_FILE` are secrets. Prefer the `*_FILE` form or a secret store, never commit the key, and use a long random value generated on the host. Without a key `code-hostd` fails closed: `auto:` read-only commands still work but every approved write or command is refused. Signed approvals expire after about two minutes and a nonce cannot be replayed. `code-hostd` is a privileged root broker for the whole host, so leave its profile off unless you want ERI Code to operate the server.

## code-docker-proxy

The proxy is the only holder of the Docker socket for these features and allows a small set of container shapes. In the default mode it serves the coding sandboxes; in isolated mode (used by the attachment gate) it permits exactly one pinned image and command.

| Variable | Default | What it does |
|---|---|---|
| `DOCKER_PROXY_MAX_CPUS` | `8` | Ceiling for the CPUs a container may request (decimal count). A create request above it is refused. In `docker-compose.code.yml` it follows `CODE_SANDBOX_CPUS` (default `6`); for the attachment sandbox compose sets `1`. |
| `DOCKER_PROXY_MAX_PIDS` | `1024` | Ceiling for the process limit of a container. Compose sets `512` for the coding sandbox (the runner asks for 512) and `64` for the attachment sandbox. |
| `DOCKER_PROXY_PINNED_ARGV` | empty | Isolated mode only: the one command the sandbox image may run, split like a shell line (the attachment overlay sets `python -m brain_core.attachments.worker`). Isolated mode refuses to start without it; it is ignored otherwise. |
| `ERI_PLATFORMS_FILE` | unset: `platforms.json` shipped in the image | Path of a JSON file of host platform profiles (forbidden bind paths and read-deny trees) that replaces the built-in one. Read by `code-runner` and `code-docker-proxy`, together with `ERI_HOST_PLATFORM`, which selects the profile. |

Keep `DOCKER_PROXY_MAX_CPUS` and `DOCKER_PROXY_MAX_PIDS` at or above what the caller requests, otherwise the sandbox is refused at creation. These are limits that protect the host, so do not raise them past what a sandbox really needs. `ERI_PLATFORMS_FILE` is a security control: it lists the host paths sandboxes must never see. A custom file can only weaken the defaults, so mount it read-only and prefer the shipped file. If neither the override nor the bundled file is found, the service fails at start with `platform profiles not found`.

## attachment gate

The gate receives untrusted mail and chat attachments, scans them with ClamAV and, depending on the trust mode, opens them in a one-shot sandbox. Enable it with `--profile attachments`; the remaining `ATTACH_*` settings are in `.env.example`.

| Variable | Default | What it does |
|---|---|---|
| `ATTACH_PURGE_LOOP` | `1` | `1` starts the background retention task that sweeps and purges old originals and audit rows about once an hour. Any other value disables it. Tests set `0`; leave it at `1` in production or retention is never enforced. |
| `ATTACH_STATE_DIR` | `/state` | Folder where the gate keeps its originals and audit database. Compose mounts the `attachment-state` volume there. Treat it as hostile content: it holds untrusted files, so never share it with another service. |
| `ATTACH_UPLOAD_TIMEOUT_S` | `300` | Seconds the gate waits for a whole upload body to arrive. The body is streamed to a spool file on the state volume; an upload slower than this is discarded and answered `408`. Raise it only for very slow links. |
| `CLAMD_ADDRESS` | `tcp://attachment-clamav:3310` | Address of the ClamAV daemon, as `tcp://host:port`. Compose points it at the `attachment-clamav` container on the internal `attachments` network. Change it only to use your own clamd, which must be reachable from the gate and nowhere else. |

Retention periods are set with `ATTACH_RETENTION_DAYS` and `ATTACH_AUDIT_RETENTION_DAYS` (see `.env.example`); `ATTACH_PURGE_LOOP` is what applies them. The gate has no route out and uses the isolated proxy instead of the host socket; keep it that way.

## Unused

| Variable | Default | What it does |
|---|---|---|
| `CODE_PATH` | `second-brain` | Not read by the services. Used only by the manual script `code-runner/scripts/e2e_session.py` to pick the project folder name for a test session. |
| `ASSIST_TOKEN_FILE` | none (required by the script) | Not read by the services. Used only by `code-runner/scripts/e2e_session.py`: path of a file holding a brain-assist app token. Treat that file as a secret and use a throwaway session, never production. |

## Approval modes: what Semi-auto and Full-auto do with server commands

- **Semi-auto** asks for a server command the classifier does not recognise as a read, as the session's own toolchain in its worktree, or as a snapshotted cleanup of that worktree. This holds for administrators too (spec 998.2d). Reads, own-worktree tests/builds/lint/git add-commit, snapshotted cleanups and a plain `curl` GET stay automatic.
- **Full-auto** stays open to everyone, under the floor (push/merge to main, deletes outside the worktree, services, databases, secrets, data leaving). For a person who is not an administrator an unclassified server command (`host_exec`, `host_unchecked`) still asks, until the positive allowlist for non-admins lands. An administrator in explicit Full-auto is unchanged.
