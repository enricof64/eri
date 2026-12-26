# SPDX-License-Identifier: MPL-2.0
"""Configuration from environment variables (read once; tests call `reset()`).

Every deployment detail (paths, uid/gid, images, networks, URLs, secrets) is
an environment variable: nothing about a particular host is baked in.
Secrets are read from files (`*_FILE`), never from the image.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional, Tuple

from . import hostplatform, netguard

# The one built-in default model name of the runner (code maps when no env names one). Same value as
# `brain_core.llm_guard.RAW_MODEL`, repeated because the runner image does not ship brain_core; `eri*` is reserved
# for the ERI Brain endpoint, the raw model of LiteLLM is `local-*`.
DEFAULT_RAW_MODEL = "local-nothink"  # model-name:allow (the runner's single built-in default model name)


def _num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _hours(v: str, default: Tuple[int, int] = (1, 6)) -> Tuple[int, int]:
    """`CODE_MAPS_NIGHT` = `start-end`, local hours 0-24 (`1-6`: 01:00 to
    05:59; `22-5` wraps midnight). Anything else = the default."""
    try:
        a, b = (int(x) for x in str(v or "").split("-", 1))
    except ValueError:
        return default
    return (a, b) if 0 <= a <= 23 and 0 <= b <= 24 and a != b else default


def _int(name: str, default: int) -> int:
    return int(_num(name, default))


def read_secret(path: str) -> str:
    """The content of a secret file, stripped; '' when unset or unreadable."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


@dataclass(frozen=True)
class Settings:
    # Workspaces. `root` is the path INSIDE the runner; `host_root` the same
    # directory on the Docker host (bind mounts of sandboxes are resolved by
    # the daemon, i.e. on the host). Mount the share at the same path in the
    # runner and they are equal.
    root: str = "/projects"
    host_root: str = "/projects"
    worktree_prefix: str = "wt-code-"
    state_dir: str = "/data"
    host_state_dir: str = "/data"
    file_uid: int = 1000
    file_gid: int = 1000
    # Sandbox
    sandbox_image: str = "code-sandbox:latest"
    sandbox_network: str = "code-sandbox"
    egress_url: str = "http://code-egress:8080/v1"
    mem: str = "6g"
    cpus: str = "6"
    pids: int = 512
    docker_bin: str = "docker"
    # Where the docker CLI talks to (DOCKER_HOST): code-docker-proxy, never
    # the raw host socket (SPEC §25.1). `docker_direct` is a dev-only opt-out.
    docker_host: str = ""
    docker_direct: bool = False
    # Budgets (per prompt)
    wall_s: float = 86400.0             # one prompt: a 24 h safety net (SPEC §25.22; §97.3 had 45 min)
    stall_s: float = 600.0
    max_llm_calls: int = 100000         # one prompt: a safety net only (SPEC §25.22; §97.3 had 150)
    approval_timeout_s: float = 150.0
    # Project secrets (design §13.2): the tools are offered only when on; the sealed store needs a key file
    project_secrets: bool = False
    secrets_key_file: str = ""
    secret_timeout_s: float = 900.0
    # Engine
    engine: str = "pi"
    # Git identity of the runner's commits
    git_name: str = "ERI Code"
    git_email: str = "eri-code@localhost"
    # SPEC §124.4: the author of the session's commits when brain-assist sends
    # none for the person's connection ("Name <email>"); empty = CODE_GITHUB_USER_*
    # when both are set, else git_name/git_email above
    commit_author: str = ""
    # Auth: brain-assist -> runner
    token: str = ""
    # Shared HMAC key runner <-> egress proxy (sandbox session tokens)
    egress_key: str = ""
    # Callbacks to brain-assist (approval requests are pulled by brain-assist
    # through the event stream). One callback (SPEC §88): at push/PR time the
    # runner asks brain-assist for a GitHub App token of the session's repo,
    # authenticated with `token` above. Empty = no App, the PAT below only.
    assist_url: str = ""
    github_token: str = ""
    github_user_name: str = ""   # full access: author identity for commits
    github_user_email: str = ""
    github_api: str = "https://api.github.com"
    policy_file: str = ""
    direct_max_mb: int = 500
    # the runner's automatic commits (WIP, «Tieni», «Apri PR», checkpoints,
    # git_publish of every change): an untracked file larger than this is
    # never swept in, and a staged set above the totals is refused (SPEC §136)
    autocommit_file_mb: float = 5.0
    autocommit_max_files: int = 2000
    autocommit_max_mb: float = 50.0
    # share_file (SPEC §137): one shared file at most this big, and the
    # session's shared files at most this much in total
    share_max_mb: float = 300.0
    share_total_mb: float = 1024.0
    # the read-only file browser (SPEC §147): a preview at most this big, a
    # download at most this big
    browse_preview_kb: float = 1024.0
    browse_max_mb: float = 300.0
    check_timeout_s: float = 600.0
    reply_language: str = "Italian"
    # P3 hardening: disk guard, stale-worktree cleanup, orphan reconciliation
    min_free_gb: float = 10.0
    min_free_pct: float = 3.0
    gc_days: float = 14.0               # 0 = automatic cleanup off
    gc_interval_s: float = 21600.0
    reconcile_s: float = 300.0
    context_chars: int = 6000           # cap of the project-context block
    # Full access (SPEC §83): the sandbox network is NOT internal — it reaches
    # the internet. Gated by the policy matrix (phone for risky actions),
    # scoped credentials (GitHub, MCP) and the full Pi toolset.
    full_access: bool = False
    # only this profile may open full-access sessions: the scoped credentials
    # (GitHub, MCP) are personal, so a session of another profile must not
    # inherit them (SPEC §83.3)
    full_access_owner: str = "owner"
    # Egress gateway (docs/dev/eri-code-egress-gateway.md), OFF unless CODE_GATEWAY=1 and only meaningful in
    # full access: the sandboxes then run on `gateway_network` (INTERNAL, peers: the gateway and the egress proxy)
    # and reach the internet only through the gateway. `gateway_ip`: the gateway's address on that network (proxy
    # and DNS of the sandboxes); `gateway_egress_url`: the egress proxy by ADDRESS on the same network (the
    # sandbox's DNS is the gateway, which answers allowlisted names only); `gateway_health_url`: how the runner
    # asks the gateway whether it is up (its own control network).
    gateway: bool = False
    gateway_network: str = "code-sandbox-gw"
    gateway_ip: str = ""
    gateway_port: int = 3128
    gateway_egress_url: str = ""
    gateway_health_url: str = "http://code-gateway:3128/health"
    gateway_key: str = ""
    # a gateway token is tied to the first peer (the sandbox address) that uses it; and may be shorter-lived than the run
    gateway_bind_peer: bool = False
    gateway_token_ttl_s: float = 0.0           # 0 = as long as the run (a running container cannot be handed a new token)
    gateway_probe: str = "github.com:443"      # self-test: a host that must be tunnelable
    # remote MCP servers wired in a full-access session: set = wired. The
    # sandbox reaches them ONLY through the egress proxy, which holds their
    # bearer (CODE_MCP_TOKEN_FILE on the proxy, never on the runner side)
    mcp_brain_url: str = ""
    mcp_coding_url: str = ""
    # Brain MCP in sandbox sessions (docs/operate/code-brain-mcp.md). True = as always; False = only the sessions of
    # the host projects (CODE_HOST_PROJECTS) get it, every other session is written the Coding MCP alone
    brain_mcp_in_sandbox: bool = True
    # Coding MCP scoped to the session's own project (docs/operate/code-coding-scope.md): the project goes into the token
    coding_scope: bool = False
    # egress MCP guard (docs/operate/mcp-guard.md): off | audit | enforce; the proof key signs per-call grants
    mcp_guard: str = "off"
    mcp_proof_key: str = field(default="", repr=False)
    mcp_token_ttl_s: int = 0         # >0: the MCP token of a run lives at most this long
    pi_extra_dir: str = ""
    # Semi-auto / Full-auto (SPEC §25.22): per-session caps, 0 = no cap (the default)
    auto_max_wall_s: float = 0.0        # total agent time per session
    auto_max_llm_calls: int = 0         # total LLM calls per session
    auto_max_failures: int = 6          # consecutive failed tool calls: the session PAUSES
    auto_registry_egress: bool = False  # Auto: pip/npm through code-egress (also needs it there)
    # «+1 h» from the app (SPEC §97.3): what one extension adds (session caps
    # in Auto, and the running prompt's limits in every mode)
    extend_s: float = 3600.0
    extend_llm_calls: int = 150
    # early warning before a limit (`budget_warning` event, a push when nobody watches)
    warn_s: float = 300.0
    warn_llm_calls: int = 10
    # merge of the session's PR (SPEC §97.4): the method asked when the repo allows it
    merge_method: str = "squash"
    # Full-auto (SPEC §25.22, the old Bypass gate): off unless the operator
    # enables it; even then never on a direct folder or in a work space
    permission_bypass: bool = False
    plan_agent_verify: bool = True      # Plan: an agent review before archiving
    openspec_timeout_s: float = 120.0
    plan_max_tasks: int = 60            # tasks executed per run at most
    # The session board (SPEC §779): the agent's own Kanban. Off by default; `board_model_plan` is a second,
    # separate switch for the model-written plan (`board_plan`, the model's `board_add`): off until the
    # 10-task acceptance run says it is no worse than no board.
    board_enabled: bool = False
    board_model_plan: bool = False
    # The board's children (SPEC §779, phase F3): parallel read-only sub-agents and the clean packet of a private
    # session. Off by default; needs `board_enabled` too. A child is a headless engine of its own (see session_kids.py).
    subagents_enabled: bool = False
    # Code graph + coding journal for the sandbox's graph_* tools (SPEC §28.4):
    # the eri-coding MCP, bearer read from a FILE (never env, never the sandbox)
    graph_mcp_url: str = ""
    graph_mcp_token: str = field(default="", repr=False)
    graph_timeout_s: float = 30.0
    graph_chars: int = 12000
    # Clone sessions (SPEC §28.2): `git clone` / `git fetch` time limit
    clone_timeout_s: float = 600.0
    # Host tools (SPEC §27.7). `host_projects`: top-level projects whose
    # sessions get host_ls/host_read/host_write/host_exec (`*` = every
    # project, empty = none). `hostd_socket`: the code-hostd broker; unset =
    # legacy in-runner execution (server root bind-mounted at /host).
    host_projects: Tuple[str, ...] = ("server",)
    hostd_socket: str = ""
    # Host tools on request (SPEC §27.9): in every other session they start
    # OFF and the owner can turn them on for that session with a phone
    # approval, for `host_grant_hours`. `host_owners`: the people who may turn
    # them on in a WORK SPACE's session (empty = nobody); in the personal
    # space, when set, also restricts who may.
    host_on_request: bool = True
    host_grant_hours: float = 8.0
    host_owners: Tuple[str, ...] = ()
    # SPEC §25.22: hosts the owner knows (suffix match, besides the forges and
    # the package registries): after a private read, Semi-/Full-auto send data
    # there without a tap; containers ERI Code depends on (never stopped,
    # recreated or deleted by Full-auto; asked in the other modes)
    known_hosts: Tuple[str, ...] = ()
    # SPEC §138.1: public artifact hosts a plain download may reach after a
    # private read with its normal decision (`netguard`; `none` = no host)
    exfil_download_hosts: Tuple[str, ...] = netguard.DEFAULT_DOWNLOAD_HOSTS
    # SPEC §25.22: the server tools are on from the start in every personal
    # session of a person who may turn them on (0 = the §27.9 on-request flow)
    host_default_on: bool = True
    protected_containers: Tuple[str, ...] = ("code-runner", "code-hostd", "code-egress", "code-gateway",
                                             "code-docker-proxy", "brain-assist", "llama-swap", "litellm")
    # Local forks (SPEC §86): main repos OUTSIDE the root whose worktrees live
    # in it (mounted at the same path in the runner); the age of an
    # «abbandonato» fork; the wait after the last activity before a git-only
    # proof makes a fork «già unito»; the optional daily cleanup (off by
    # default) and how long trashed clones are kept
    forks_extra_repos: Tuple[str, ...] = ()
    forks_stale_days: float = 30.0
    forks_grace_h: float = 6.0
    forks_autoclean: bool = False
    forks_autoclean_interval_s: float = 86400.0
    forks_trash_days: float = 30.0
    # Shared read-only toolchains (SPEC §135): the HOST directory filled by
    # scripts/toolchains_fill.py, mounted read-only at /opt/eri-toolchains in
    # every sandbox; where the runner sees it (read-only is enough; default =
    # the same path); the cap of the per-session npm cache seed; the image's
    # PATH, which stays first (the toolchains are appended after it)
    toolchains_dir: str = ""
    toolchains_runner_dir: str = ""
    toolchains_npm_seed_mb: int = 2048
    sandbox_base_path: str = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    # ERI Chat's `python` tool (SPEC §158): short network-less runs in the
    # sandbox image. Off = the endpoint answers 503. Per run: memory (= swap),
    # CPUs, pids, the wall-time cap; warm workers kept ready; runs at once;
    # the packages installed (offline) from the shared toolchains' wheels;
    # how long a conversation's scratch files are kept.
    py_enabled: bool = True
    py_mem: str = "1536m"
    py_cpus: str = "2"
    py_pids: int = 128
    py_timeout_s: float = 30.0
    py_max_timeout_s: float = 120.0
    py_pool: int = 1
    py_concurrency: int = 2
    py_packages: Tuple[str, ...] = ("numpy", "pandas", "python-dateutil", "matplotlib",
                                    "numpy-financial", "openpyxl", "tzdata", "scipy", "sympy", "statsmodels",
                                    "scikit-learn", "networkx", "seaborn", "pint", "tabulate",
                                    "beautifulsoup4", "lxml", "pypdf", "reportlab", "python-docx",
                                    "python-pptx", "xlsxwriter")
    py_scratch_days: float = 7.0
    # Code maps (SPEC §181): Floorplan runs in a `maps` job of the sandbox.
    # `maps_dir`: the server-side store (CODE_MAPS_DIR, default <state>/maps);
    # `maps_network`: an INTERNAL network whose only peer is the egress proxy,
    # in every regime (default: the sandbox network, refused when not
    # internal); the model (a local alias, SPEC §181 decision 7); the wall
    # time and the token cap of one run (input + output, cache reads not
    # counted); the store's size cap per project; how many runs of the
    # history are kept.
    maps_enabled: bool = True
    maps_dir: str = ""
    maps_network: str = ""
    maps_model: str = DEFAULT_RAW_MODEL
    maps_context: int = 122880
    maps_timeout_s: float = 7200.0
    maps_max_tokens: int = 3_000_000
    maps_max_mb: float = 50.0
    maps_history: int = 10
    maps_mem: str = "6g"
    maps_cpus: str = "4"
    # P2 (SPEC §181.15): the automatic refresh of `maps.auto` projects — how
    # often the default branches are read (0 = off), the debounce after a
    # move (several merges coalesce, capped at `maps_auto_max_wait_s` after
    # the first one), the night window (local hours [start, end)) of first
    # maps and of the weekly sweep, and the sweep's period.
    maps_auto_poll_s: float = 300.0
    maps_auto_debounce_s: float = 900.0
    maps_auto_max_wait_s: float = 3600.0
    maps_night: Tuple[int, int] = (1, 6)
    maps_weekly_s: float = 7 * 86400.0
    maps_recent_chars: int = 12000
    # P4 (SPEC §181.17): Archify diagrams on demand — the wall time and the
    # token cap of one diagram, and how many diagrams a project keeps.
    maps_archify_timeout_s: float = 2700.0
    maps_archify_max_tokens: int = 800_000
    maps_archify_max: int = 50

    @staticmethod
    def from_env() -> "Settings":
        e = os.environ
        root = e.get("CODE_ROOT", "/projects").rstrip("/") or "/"
        state = e.get("CODE_STATE_DIR", "/data").rstrip("/") or "/"
        return Settings(
            root=root,
            host_root=(e.get("CODE_HOST_ROOT", "") or root).rstrip("/") or "/",
            worktree_prefix=e.get("CODE_WORKTREE_PREFIX", "wt-code-") or "wt-code-",
            state_dir=state,
            host_state_dir=(e.get("CODE_HOST_STATE_DIR", "") or state).rstrip("/") or "/",
            file_uid=_int("CODE_FILE_UID", 1000),
            file_gid=_int("CODE_FILE_GID", 1000),
            sandbox_image=e.get("CODE_SANDBOX_IMAGE", "code-sandbox:latest"),
            sandbox_network=e.get("CODE_SANDBOX_NETWORK", "code-sandbox"),
            egress_url=e.get("CODE_EGRESS_URL", "http://code-egress:8080/v1").rstrip("/"),
            mem=e.get("CODE_SANDBOX_MEM", "6g"),
            cpus=e.get("CODE_SANDBOX_CPUS", "6"),
            pids=_int("CODE_SANDBOX_PIDS", 512),
            docker_bin=e.get("CODE_DOCKER_BIN", "docker"),
            docker_host=e.get("DOCKER_HOST", ""),
            docker_direct=e.get("CODE_DOCKER_DIRECT", "") in ("1", "true", "yes"),
            wall_s=_num("CODE_WALL_S", 86400),
            stall_s=_num("CODE_STALL_S", 600),
            max_llm_calls=_int("CODE_MAX_LLM_CALLS", 100000),
            approval_timeout_s=_num("CODE_APPROVAL_TIMEOUT_S", 150),
            project_secrets=e.get("CODE_PROJECT_SECRETS", "").strip().lower() in ("1", "true", "yes", "on"),
            secrets_key_file=e.get("CODE_SECRETS_KEY_FILE", ""),
            secret_timeout_s=_num("CODE_SECRET_TIMEOUT_S", 900),
            engine=e.get("CODE_ENGINE", "pi"),
            git_name=e.get("CODE_GIT_NAME", "ERI Code"),
            git_email=e.get("CODE_GIT_EMAIL", "eri-code@localhost"),
            commit_author=e.get("CODE_COMMIT_AUTHOR", "").strip(),
            token=read_secret(e.get("CODE_RUNNER_TOKEN_FILE", "")) or e.get("CODE_RUNNER_TOKEN", ""),
            egress_key=read_secret(e.get("CODE_EGRESS_KEY_FILE", "")) or e.get("CODE_EGRESS_KEY", ""),
            assist_url=e.get("CODE_ASSIST_URL", "").strip().rstrip("/"),
            github_token=read_secret(e.get("CODE_GITHUB_TOKEN_FILE", "")),
            github_user_name=e.get("CODE_GITHUB_USER_NAME", "").strip(),
            github_user_email=e.get("CODE_GITHUB_USER_EMAIL", "").strip(),
            github_api=e.get("CODE_GITHUB_API", "https://api.github.com").rstrip("/"),
            policy_file=e.get("CODE_POLICY_FILE", ""),
            direct_max_mb=_int("CODE_DIRECT_MAX_MB", 500),
            autocommit_file_mb=max(0.01, _num("CODE_AUTOCOMMIT_FILE_MB", 5)),
            autocommit_max_files=max(1, _int("CODE_AUTOCOMMIT_MAX_FILES", 2000)),
            autocommit_max_mb=max(0.01, _num("CODE_AUTOCOMMIT_MAX_MB", 50)),
            share_max_mb=max(0.01, _num("CODE_SHARE_MAX_MB", 300)),
            share_total_mb=max(0.01, _num("CODE_SHARE_TOTAL_MB", 1024)),
            browse_preview_kb=max(1.0, _num("CODE_BROWSE_PREVIEW_KB", 1024)),
            browse_max_mb=max(0.01, _num("CODE_BROWSE_MAX_MB", 300)),
            check_timeout_s=_num("CODE_CHECK_TIMEOUT_S", 600),
            # language of the agent's answers (code stays English); `off` = no instruction
            reply_language=(e.get("CODE_REPLY_LANGUAGE") or e.get("ASSISTANT_LANGUAGE") or "Italian").strip(),
            min_free_gb=_num("CODE_MIN_FREE_GB", 10),
            min_free_pct=_num("CODE_MIN_FREE_PCT", 3),
            gc_days=_num("CODE_WORKTREE_GC_DAYS", 14),
            gc_interval_s=_num("CODE_GC_INTERVAL_S", 21600),
            reconcile_s=_num("CODE_RECONCILE_S", 300),
            context_chars=_int("CODE_CONTEXT_CHARS", 6000),
            full_access=e.get("CODE_FULL_ACCESS", "") in ("1", "true", "yes"),
            full_access_owner=e.get("CODE_FULL_ACCESS_OWNER", "owner").strip() or "owner",
            gateway=e.get("CODE_GATEWAY", "") in ("1", "true", "yes"),
            gateway_network=e.get("CODE_GATEWAY_NETWORK", "code-sandbox-gw").strip() or "code-sandbox-gw",
            gateway_ip=e.get("CODE_GATEWAY_IP", "").strip(),
            gateway_port=_int("CODE_GATEWAY_PORT", 3128),
            gateway_egress_url=e.get("CODE_GATEWAY_EGRESS_URL", "").strip().rstrip("/"),
            gateway_health_url=e.get("CODE_GATEWAY_HEALTH_URL", "http://code-gateway:3128/health").strip(),
            gateway_probe=e.get("CODE_GATEWAY_PROBE", "github.com:443").strip() or "github.com:443",
            gateway_key=read_secret(e.get("CODE_GATEWAY_KEY_FILE", "")) or e.get("CODE_GATEWAY_KEY", ""),
            gateway_bind_peer=e.get("CODE_GATEWAY_BIND_PEER", "") in ("1", "true", "yes"),
            gateway_token_ttl_s=max(0.0, float(_num("CODE_GATEWAY_TOKEN_TTL_S", 0))),
            mcp_brain_url=e.get("CODE_MCP_BRAIN_URL", "").strip().rstrip("/"),
            mcp_coding_url=e.get("CODE_MCP_CODING_URL", "").strip().rstrip("/"),
            coding_scope=e.get("CODE_CODING_MCP_SCOPE", "") in ("1", "true", "yes"),
            brain_mcp_in_sandbox=e.get("CODE_BRAIN_MCP_IN_SANDBOX", "1").strip().lower() not in ("0", "false", "no", "off"),
            mcp_guard=(e.get("CODE_MCP_GUARD", "off").strip().lower()
                       if e.get("CODE_MCP_GUARD", "off").strip().lower() in ("off", "audit", "enforce") else "off"),
            mcp_proof_key=read_secret(e.get("CODE_MCP_PROOF_KEY_FILE", "")) or e.get("CODE_MCP_PROOF_KEY", ""),
            mcp_token_ttl_s=_int("CODE_MCP_TOKEN_TTL_S", 0),
            pi_extra_dir=e.get("CODE_PI_EXTRA_DIR", "").strip(),
            auto_max_wall_s=_num("CODE_AUTO_MAX_WALL_S", 0),
            auto_max_llm_calls=_int("CODE_AUTO_MAX_LLM_CALLS", 0),
            auto_max_failures=_int("CODE_AUTO_MAX_FAILURES", 6),
            auto_registry_egress=e.get("CODE_AUTO_REGISTRY_EGRESS", "") in ("1", "true", "yes"),
            extend_s=max(60.0, _num("CODE_EXTEND_S", 3600)),
            extend_llm_calls=max(0, _int("CODE_EXTEND_LLM_CALLS", 150)),
            warn_s=max(0.0, _num("CODE_WARN_S", 300)),
            warn_llm_calls=max(0, _int("CODE_WARN_LLM_CALLS", 10)),
            merge_method=(e.get("CODE_MERGE_METHOD", "squash").strip().lower()
                          if e.get("CODE_MERGE_METHOD", "squash").strip().lower() in ("squash", "merge", "rebase")
                          else "squash"),
            permission_bypass=e.get("CODE_PERMISSION_BYPASS", "") in ("1", "true", "yes"),
            plan_agent_verify=e.get("CODE_PLAN_AGENT_VERIFY", "1") not in ("0", "false", "no"),
            openspec_timeout_s=_num("CODE_OPENSPEC_TIMEOUT_S", 120),
            plan_max_tasks=_int("CODE_PLAN_MAX_TASKS", 60),
            board_enabled=e.get("CODE_BOARD", "") in ("1", "true", "yes"),
            board_model_plan=e.get("CODE_BOARD_MODEL_PLAN", "") in ("1", "true", "yes"),
            subagents_enabled=e.get("CODE_SUBAGENTS", "") in ("1", "true", "yes"),
            graph_mcp_url=e.get("CODE_GRAPH_MCP_URL", "").strip(),
            graph_mcp_token=read_secret(e.get("CODE_GRAPH_MCP_TOKEN_FILE", "")),
            graph_timeout_s=_num("CODE_GRAPH_TIMEOUT_S", 30),
            graph_chars=_int("CODE_GRAPH_CHARS", 12000),
            clone_timeout_s=_num("CODE_CLONE_TIMEOUT_S", 600),
            host_projects=tuple(x.strip() for x in e.get("CODE_HOST_PROJECTS", "server").split(",")
                                if x.strip()),
            hostd_socket=e.get("CODE_HOSTD_SOCKET", "").strip(),
            host_on_request=e.get("CODE_HOST_ON_REQUEST", "1") not in ("0", "false", "no"),
            host_grant_hours=max(0.25, min(_num("CODE_HOST_GRANT_HOURS", 8), 72)),
            host_owners=tuple(x.strip().lower() for x in e.get("CODE_HOST_OWNERS", "").split(",") if x.strip()),
            host_default_on=e.get("CODE_HOST_DEFAULT_ON", "1") not in ("0", "false", "no"),
            known_hosts=tuple(x.strip().lower() for x in e.get("CODE_KNOWN_HOSTS", "").split(",") if x.strip()),
            exfil_download_hosts=netguard.parse_hosts(e.get("CODE_EXFIL_DOWNLOAD_HOSTS")),
            protected_containers=tuple(x.strip() for x in e.get(
                "CODE_PROTECTED_CONTAINERS", "code-runner,code-hostd,code-egress,code-gateway,code-docker-proxy,brain-assist,"
                "llama-swap,litellm").split(",") if x.strip()),
            forks_extra_repos=tuple(x.strip().rstrip("/") for x in e.get("CODE_FORKS_EXTRA_REPOS", "").split(",")
                                    if x.strip().startswith("/")),
            forks_stale_days=_num("CODE_FORKS_STALE_DAYS", 30),
            forks_grace_h=_num("CODE_FORKS_GRACE_H", 6),
            forks_autoclean=e.get("CODE_FORKS_AUTOCLEAN", "") in ("1", "true", "yes"),
            forks_autoclean_interval_s=_num("CODE_FORKS_AUTOCLEAN_INTERVAL_S", 86400),
            forks_trash_days=_num("CODE_FORKS_TRASH_DAYS", 30),
            toolchains_dir=(e.get("CODE_TOOLCHAINS_DIR", "").strip().rstrip("/")
                            if e.get("CODE_TOOLCHAINS_DIR", "").strip().startswith("/") else ""),
            toolchains_runner_dir=e.get("CODE_TOOLCHAINS_RUNNER_DIR", "").strip().rstrip("/"),
            toolchains_npm_seed_mb=max(0, _int("CODE_TOOLCHAINS_NPM_SEED_MB", 2048)),
            sandbox_base_path=(e.get("CODE_SANDBOX_PATH", "").strip()
                               or "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
            py_enabled=e.get("CODE_PYTHON", "1").strip().lower() not in ("0", "false", "no", "off"),
            py_mem=e.get("CODE_PYTHON_MEM", "1536m").strip() or "1536m",
            py_cpus=e.get("CODE_PYTHON_CPUS", "2").strip() or "2",
            py_pids=max(16, _int("CODE_PYTHON_PIDS", 128)),
            py_timeout_s=max(1.0, _num("CODE_PYTHON_TIMEOUT_S", 30)),
            py_max_timeout_s=max(1.0, _num("CODE_PYTHON_MAX_TIMEOUT_S", 120)),
            py_pool=max(0, min(4, _int("CODE_PYTHON_POOL", 1))),
            py_concurrency=max(1, _int("CODE_PYTHON_CONCURRENCY", 2)),
            py_packages=tuple(x.strip() for x in e.get(
                "CODE_PYTHON_PACKAGES", "numpy,pandas,python-dateutil,matplotlib,numpy-financial,openpyxl,tzdata,scipy,sympy,statsmodels,scikit-learn,networkx,seaborn,pint,tabulate,beautifulsoup4,lxml,pypdf,reportlab,python-docx,python-pptx,xlsxwriter"
            ).split(",") if x.strip()),
            py_scratch_days=max(0.1, _num("CODE_PYTHON_SCRATCH_DAYS", 7)),
            maps_enabled=e.get("CODE_MAPS", "1").strip().lower() not in ("0", "false", "no", "off"),
            maps_dir=(e.get("CODE_MAPS_DIR", "").strip().rstrip("/") or os.path.join(state, "maps")),
            maps_network=(e.get("CODE_MAPS_NETWORK", "").strip()
                          or e.get("CODE_SANDBOX_NETWORK", "code-sandbox")),
            maps_model=(e.get("CODE_MAPS_MODEL", "").strip() or e.get("LLM_MODEL_FAST", "").strip()
                        or e.get("LLM_MODEL", "").strip() or DEFAULT_RAW_MODEL),
            maps_context=max(8192, _int("CODE_MAPS_CONTEXT", 122880)),
            maps_timeout_s=max(60.0, _num("CODE_MAPS_TIMEOUT_S", 7200)),
            maps_max_tokens=max(10_000, _int("CODE_MAPS_MAX_TOKENS", 3_000_000)),
            maps_max_mb=max(1.0, _num("CODE_MAPS_MAX_MB", 50)),
            maps_history=max(1, _int("CODE_MAPS_HISTORY", 10)),
            maps_mem=e.get("CODE_MAPS_MEM", "").strip() or "6g",
            maps_cpus=e.get("CODE_MAPS_CPUS", "").strip() or "4",
            maps_auto_poll_s=max(0.0, _num("CODE_MAPS_AUTO_POLL_S", 300)),
            maps_auto_debounce_s=max(0.0, _num("CODE_MAPS_AUTO_DEBOUNCE_S", 900)),
            maps_auto_max_wait_s=max(0.0, _num("CODE_MAPS_AUTO_MAX_WAIT_S", 3600)),
            maps_night=_hours(e.get("CODE_MAPS_NIGHT", "")),
            maps_weekly_s=max(3600.0, _num("CODE_MAPS_WEEKLY_S", 7 * 86400)),
            maps_recent_chars=max(1000, _int("CODE_MAPS_RECENT_CHARS", 12000)),
            maps_archify_timeout_s=max(60.0, _num("CODE_MAPS_ARCHIFY_TIMEOUT_S", 2700)),
            maps_archify_max_tokens=max(10_000, _int("CODE_MAPS_ARCHIFY_MAX_TOKENS", 800_000)),
            maps_archify_max=max(1, _int("CODE_MAPS_ARCHIFY_MAX", 50)),
        )

    def host_path(self, runner_path: str) -> str:
        """Translate a path under `root` or `state_dir` to the Docker host."""
        for inner, outer in ((self.root, self.host_root), (self.state_dir, self.host_state_dir)):
            if runner_path == inner or runner_path.startswith(inner.rstrip("/") + "/"):
                return outer + runner_path[len(inner):]
        raise ValueError("path outside the configured roots")


RAW_SOCKETS: Tuple[str, ...] = ("unix:///var/run/docker.sock", "unix:///run/docker.sock")


def docker_problem(s: Optional[Settings] = None) -> Optional[str]:
    """Why the Docker endpoint is unsafe, or None. The runner must reach Docker
    only through code-docker-proxy (DOCKER_HOST); the raw host socket is
    root-equivalent. CODE_DOCKER_DIRECT=1 silences this (dev only)."""
    s = s or settings()
    if s.docker_direct:
        return None
    if not s.docker_host:
        return "DOCKER_HOST unset: point it at code-docker-proxy (raw socket not allowed)"
    if s.docker_host.rstrip("/") in RAW_SOCKETS:
        return "DOCKER_HOST is the raw host socket: point it at code-docker-proxy"
    return None


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings.from_env()


def reset() -> None:
    settings.cache_clear()


def forbidden_roots() -> Tuple[str, ...]:
    """Workspace roots refused outright, from the host platform profile
    (ERI_HOST_PLATFORM; Unraid: the FUSE user share, where parallel I/O froze
    the host)."""
    return hostplatform.PROFILE.workspace_forbidden_roots


def root_problem(s: Optional[Settings] = None) -> Optional[str]:
    """Why the configured root is unusable, or None (`/`, or a root under one
    of the platform profile's forbidden roots)."""
    s = s or settings()
    for bad in forbidden_roots():
        for p in (s.root, s.host_root, os.path.realpath(s.root)):
            if p == bad or p.startswith(bad + "/"):
                return f"workspace root under {bad} is not allowed"
    if s.root == "/" or s.host_root == "/":
        return "workspace root cannot be /"
    return None
