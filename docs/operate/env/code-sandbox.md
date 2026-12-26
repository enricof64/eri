[Index](README.md)

# ERI Code sandbox and attachment gate

These variables belong to two optional overlays. ERI Code (`code-runner`, `code-docker-proxy`, `code-egress`, `code-hostd`) is defined in `docker-compose.code.yml`; the attachment gate (`attachment-gate`, its restricted Docker proxy and ClamAV) lives behind the `attachments` profile of `docker-compose.yml`. Set the operator-facing ones in your `.env` file (see `.env.example`); most of the rest are set by the compose files and rarely need changing. Read [hardening](../hardening.md) first: the Docker proxy and `code-hostd` are the most security-sensitive parts of the deployment.

## code-runner

The runner starts the coding sandboxes through the restricted Docker proxy and talks to brain-assist over an internal network.

| Variable | Default | What it does |
|---|---|---|
| `CODE_RUNNER_PORT` | `8000` | TCP port the runner API listens on (all interfaces, inside the container). Compose does not set it and brain-assist reaches the runner by service name on the internal network, so leave it alone unless you also change the callers. |
| `CODE_EGRESS_PORT` | `8080` | Port the `code-egress` model proxy listens on (same image, `python -m code_runner.egress`). The runner is told to use `http://code-egress:8080/v1` through `CODE_EGRESS_URL`, so change both together. |
| `CODE_EGRESS_LLM_CALLS_PER_MIN` | `120` | Per-session budget on the model route of `code-egress`: calls per minute (token bucket). Over it the answer is 429 with `Retry-After`. `0` turns the bucket off. |
| `CODE_EGRESS_LLM_TOKENS_PER_MIN` | `6000000` | Same, for estimated tokens per minute (prompt size / 3 plus the completion asked for). `0` turns it off. |
| `CODE_EGRESS_MAX_BODY_MB` | `32` | Largest request body `code-egress` accepts on the model route. A `Content-Length` over it is refused before the body is read; a chunked body is cut at the cap. |
| `CODE_FILE_GID` | `1000` | Numeric group id the sandbox runs as and that owns files the runner creates in the project folders. Set it to the group of the host user who owns your projects. Compose reads it from `.env` with default `1000`. Pairs with `CODE_FILE_UID`. |
| `CODE_SANDBOX_CPUS` | `6` | CPU limit of each coding sandbox (decimal, as accepted by `docker run --cpus`). Compose passes the same value to the runner and, as `DOCKER_PROXY_MAX_CPUS`, to the proxy, so the proxy never refuses what the runner asks for. Pairs with `CODE_SANDBOX_MEM`. |
| `CODE_HOSTD_KEY` | unset: mutating host operations are refused | **Legacy, prefer `CODE_HOSTD_KEY_FILE`**: an environment variable shows in `docker inspect` and in `/proc/<pid>/environ`, and `code-runner` logs a warning at startup when it is set. Shared signing key (hex, at least 32 bytes, for example the output of `openssl rand -hex 32`) used to sign the phone approval of host writes and host commands. Set the same value on `code-runner` and `code-hostd` and nowhere else. |
| `CODE_HOSTD_KEY_FILE` | `/run/secrets-code/hostd-key` in `docker-compose.code.yml` (the host file is mounted read-only from `CODE_HOSTD_KEY_PATH`; unset = `/dev/null` = no key) | The default way. Path of a file holding the key. Read only when `CODE_HOSTD_KEY` is empty. The file must be a regular file, not a symlink, with no group or other permissions (mode 600). Otherwise the key counts as missing. |
| `CODE_HOSTD_KEY_PATH` | `/dev/null` (no key) | Host path of the key file that `docker-compose.code.yml` mounts read-only into `code-runner` and `code-hostd` as `CODE_HOSTD_KEY_FILE`. Owned by root, mode 0400. |
| `CODE_HOST_READ_ROOTS` | unset: only the read denylist applies | Comma-separated absolute paths; set the same value on `code-runner` and `code-hostd` (hostd reads the files). When set, `host_read`, `host_ls` and read-only server commands may read only below these roots without the owner's approval; any other path (a file nobody has listed yet) asks. The denylist still applies inside the roots. |
| `CODE_HOST_OWNERS` | unset: only administrators and the full-access owner | Comma-separated list of people (case-insensitive) who may use the server's tools from ERI Code at all, whatever the project, grant or defaults say. Unset or empty does not mean everybody: only an administrator (decided by brain-assist from its own roles) or the full-access owner is allowed, and a session without a valid policy gets no server tools. Set it on `code-runner`. |
| `ERI_PY_WORK` | `/work` | Inside the Python sandbox: the working folder that holds `inputs/`. The runner sets it to `/work` for each launch; do not change it. |
| `ERI_PY_OUT` | `/tmp/eri-py` | Inside the Python sandbox: where generated figures and output files are written. Nothing in the runner sets it, so the default always applies; tests override it. |

`CODE_HOSTD_KEY` and `CODE_HOSTD_KEY_FILE` are secrets. The compose file mounts the key from a host file (`CODE_HOSTD_KEY_PATH` in `.env`, created with `umask 077; openssl rand -hex 32 > FILE; chmod 0400 FILE`, owned by root, the same file for `code-runner` and `code-hostd`). Prefer that or a secret store, never commit the key, and use a long random value generated on the host. Without a key `code-hostd` fails closed: `auto:` read-only commands still work but every approved write or command is refused. Signed approvals expire after about two minutes and a nonce cannot be replayed. `code-hostd` is a privileged root broker for the whole host, so leave its profile off unless you want ERI Code to operate the server.

## code-docker-proxy

The proxy is the only holder of the Docker socket for these features and allows a small set of container shapes. In the default mode it serves the coding sandboxes; in isolated mode (used by the attachment gate) it permits exactly one pinned image and command.

| Variable | Default | What it does |
|---|---|---|
| `DOCKER_PROXY_MAX_CPUS` | `8` | Ceiling for the CPUs a container may request (decimal count). A create request above it is refused. In `docker-compose.code.yml` it follows `CODE_SANDBOX_CPUS` (default `6`); for the attachment sandbox compose sets `1`. |
| `DOCKER_PROXY_MAX_PIDS` | `1024` | Ceiling for the process limit of a container. Compose sets `512` for the coding sandbox (the runner asks for 512) and `64` for the attachment sandbox. |
| `DOCKER_PROXY_PINNED_ARGV` | empty | Isolated mode only: the one command the sandbox image may run, split like a shell line (the attachment overlay sets `python -m brain_core.attachments.worker`). Isolated mode refuses to start without it; it is ignored otherwise. |
| `ERI_PLATFORMS_FILE` | unset: `platforms.json` shipped in the image | Path of a JSON file of host platform profiles (forbidden bind paths and read-deny trees) that replaces the built-in one. Read by `code-runner` and `code-docker-proxy`, together with `ERI_HOST_PLATFORM`, which selects the profile. |

Keep `DOCKER_PROXY_MAX_CPUS` and `DOCKER_PROXY_MAX_PIDS` at or above what the caller requests, otherwise the sandbox is refused at creation. These are limits that protect the host, so do not raise them past what a sandbox really needs. `ERI_PLATFORMS_FILE` is a security control: it lists the host paths sandboxes must never see. A custom file can only weaken the defaults, so mount it read-only and prefer the shipped file. If neither the override nor the bundled file is found, the service fails at start with `platform profiles not found`.

## code-gateway

The optional egress gateway ([guide](../code-gateway.md)). Set on the `code-gateway` service.

| Variable | Default | What it does |
|---|---|---|
| `CODE_GATEWAY_KEY` | unset: the gateway reports not configured and refuses every tunnel | Signing key for session tokens (hex, at least 32 bytes). Different from `CODE_EGRESS_KEY` on purpose. Set the same value on the gateway and, once supported, on `code-runner`, and nowhere else. |
| `CODE_GATEWAY_KEY_FILE` | unset | Alternative to the key: path of a file holding it. Read only when `CODE_GATEWAY_KEY` is empty. |
| `CODE_GATEWAY_ALLOW` | empty | Comma-separated extra hosts: `docs.example.org` (exact) or `*.cdn.example.net` (subdomains only). Entries under paste, file-sharing, object-storage, static-hosting or chat domains, IPs and one-label wildcards are rejected and logged. |
| `CODE_GATEWAY_NO_DEFAULTS` | unset | `1` drops the built-in list (git forge, package registries, documentation, model hub): only `CODE_GATEWAY_ALLOW` applies. |
| `CODE_GATEWAY_PORTS` | `443` | Comma-separated destination ports a tunnel may use. |
| `CODE_GATEWAY_BIND` | `0.0.0.0` | Address the proxy and the DNS forwarder listen on inside the container. |
| `CODE_GATEWAY_PORT` | `3128` | TCP port of the proxy (and of `/health`). |
| `CODE_GATEWAY_DNS_PORT` | `53` | UDP port of the DNS forwarder; `0` turns it off. Port 53 as an unprivileged user needs the sysctl the compose file sets. |
| `CODE_GATEWAY_ALERT_UP_MB` | `50` | Upload volume per session after which an `alert` is logged (once). |
| `CODE_GATEWAY_MAX_UP_MB` | `200` | Hard cap of upload per session: the tunnels are cut and new ones refused. |
| `CODE_GATEWAY_DENY_BURST` | `20` | Denied requests within a minute that raise a `deny_burst` alert. |
| `CODE_GATEWAY_MAX_CONNS` | `64` | Open tunnels per session. |
| `CODE_GATEWAY_MAX_TOTAL_CONNS` | `512` | Open client connections to the gateway in all, counted before authentication; extra ones are closed at once. |
| `CODE_GATEWAY_MAX_PEER_CONNS` | `96` | Open client connections per source address (one sandbox). |
| `CODE_GATEWAY_REQUIRE_SNI` | `1` | The TLS server name of every tunnel must equal the CONNECT host. `0` turns it off (non-TLS port only). |
| `CODE_GATEWAY_BIND_PEER` | `0` | On `code-runner`: tie each run's gateway token to the first address that uses it. |
| `CODE_GATEWAY_ICC` | `true` | Compose: `com.docker.network.bridge.enable_icc` of `code-sandbox-gw`. `false` only after `scripts/code-sandbox-icc.sh apply`, see [code-gateway](../code-gateway.md). |
| `CODE_ICC_IMAGE` / `CODE_ICC_BRIDGE` | unset | For `scripts/code-sandbox-icc.sh`: an image with python3 for `check`; the bridge device if it cannot be looked up. |
| `CODE_GATEWAY_TOKEN_TTL_S` | `0` | On `code-runner`: lifetime of a run's gateway token; `0` = as long as the run. Not refreshable inside a running container. |
| `CODE_GATEWAY_IDLE_S` | `120` | Seconds without data after which a tunnel is closed. |
| `CODE_GATEWAY_MAX_TUNNEL_S` | `3600` | Maximum lifetime of one tunnel. |
| `CODE_GATEWAY_SUBNET` | `172.29.240.0/24` | Subnet of the internal `code-sandbox-gw` network (read by compose). Change together with `CODE_GATEWAY_IP`. |
| `CODE_GATEWAY_IP` | `172.29.240.2` | Fixed address of the gateway on that network (read by compose); the sandboxes will use it as their DNS server. | <!-- privacy-guard: allow (example default) -->
## Host facts (code-hostd)

A typed, read-only tool set for sessions that need to know about the server ([design](../../dev/eri-code-host-facts.md)). Set on `code-hostd`.

| Variable | Default | What it does |
|---|---|---|
| `CODE_HOST_FACTS` | unset: the broker answers «not enabled» | `1` enables the fixed operations: container status, listening ports, folder listings, size and mode of a path, free disk space. No file contents, no environment, no command lines. |
| `CODE_FACTS_ROOTS` | unset: path operations refuse everything | Comma-separated absolute folders (on the server) under which listings and stats are allowed, after resolving links. Secret-bearing names are omitted from listings whatever the folder. |

### On the runner

Set these on `code-runner` (the compose file passes them from `.env`).

| Variable | Default | What it does |
|---|---|---|
| `CODE_GATEWAY` | `0` | `1` puts full-access sandboxes on the internal gateway network, behind the egress gateway. Ignored outside full access. The runner refuses to start a sandbox, with no fallback to the open network, unless that network is internal, the gateway answers `/health` and the key is set. |
| `CODE_GATEWAY_KEY` / `CODE_GATEWAY_KEY_FILE` | unset | The same key as on the gateway, used to mint each session's gateway token. |
| `CODE_GATEWAY_NETWORK` | `code-sandbox-gw` | Name of the internal network the sandboxes join in this regime. |
| `CODE_GATEWAY_IP` | unset | The gateway's address on that network: the sandboxes' proxy and DNS server. Compose passes the same value to `code-docker-proxy` as `DOCKER_PROXY_DNS`, the only address a sandbox may use as DNS server. |
| `CODE_GATEWAY_EGRESS_URL` | unset | The egress proxy as the sandboxes reach it: by address, because their DNS answers allowlisted names only. Compose builds it from `CODE_GATEWAY_EGRESS_IP` (default `172.29.240.3`; the fixed address of `code-egress` on that network). <!-- privacy-guard: allow (example default) --> |
| `CODE_GATEWAY_HEALTH_URL` | `http://code-gateway:3128/health` | Where the runner checks the gateway (over the internal `code-gateway-ctl` network that only the runner and the gateway share). |
| `CODE_GATEWAY_PROBE` | `github.com:443` | Host the self-test must be able to tunnel to. |
| `CODE_GATEWAY_PORT` | `3128` | Proxy port (also used by the gateway). |
| `GW_IP`, `GW_PORT`, `GW_TOK`, `GW_PROBE` | set by the runner | Inside the throwaway self-test container only (gateway address, port, a two-minute token, the host to probe). Never set them yourself. |

### On `code-docker-proxy`

| Variable | Default | What it does |
|---|---|---|
| `DOCKER_PROXY_DNS` | empty: `docker run --dns` is refused | Comma-separated addresses a create may name as its single DNS server. Compose sets it to the gateway's address. Any other value, several values or `--dns-search`/`--dns-option` are refused. |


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
