# SPDX-License-Identifier: MPL-2.0
"""The policy: which Docker API calls pass, and what a container create may ask.

Pure functions, no I/O except `os.path.realpath`/`isdir` on bind sources.

Endpoint allowlist (paths after the optional `/vX.Y` version prefix). This is
the exact set the docker CLI issues for code-runner's commands
(`docker run [-i] --rm …`, `docker kill`, `docker ps -q --filter label=…`,
`docker network inspect`), inventoried from `code_runner/sandbox.py` and
checked against a real CLI through the proxy:

    GET|HEAD /_ping, GET /version                     handshake
    POST   /containers/create                         body validated (check_create)
    POST   /containers/{id}/start|attach|wait|kill    labelled containers only
    POST   /containers/{id}/pause|unpause             labelled containers only
    POST   /containers/{id}/resize                    labelled only (CLI sends it with a TTY)
    GET    /containers/{id}/json|logs                 labelled only
    DELETE /containers/{id}                           labelled only
    GET    /containers/json                           the label filter is forced in
    GET    /networks/{name}                           configured sandbox networks only
    GET    /images/{ref}/json                         allowed images only

Everything else (exec, build, pull/push, volumes, swarm, system, events,
plugins, secrets, network create/connect, commit, archive/cp, …) is denied.

A container create is validated against an allowlist of fields: any field not
listed must be absent or empty, so a new dangerous Docker option is denied by
default instead of slipping through.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode

from .config import Config, forbidden

_VERSION = re.compile(r"^/v\d{1,2}\.\d{1,3}(?=/)")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
_NAME = re.compile(r"^/?[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
_NUM_USER = re.compile(r"^(\d{1,10})(?::(\d{1,10}))?\Z", re.ASCII)


class Denied(Exception):
    """A request the policy refuses (HTTP 403, or 400 for malformed input)."""

    def __init__(self, reason: str, status: int = 403):
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass
class Route:
    """What the server must do with an allowed request."""
    action: str                    # "forward" | "create" | "labelled" | "list"
    path: str                      # path to forward (version prefix kept)
    query: str = ""                # query string to forward (possibly rewritten)
    container: Optional[str] = None  # ref to label-check (action "labelled")
    suffix: str = ""               # path after /containers/{ref} (for the rewrite to the id)
    upgrade: bool = False          # hijacked stream (attach)
    extra: Dict[str, Any] = field(default_factory=dict)


# ── path / query hygiene ────────────────────────────────────────────────────

def split_target(target: str) -> Tuple[str, str]:
    """Raw request target -> (path, query). Rejects anything ambiguous: no
    percent-encoding in the path, no `//`, no dot segments, no absolute-form URLs."""
    if not target.startswith("/"):
        raise Denied("request target must be origin-form", 400)
    if any(c in target for c in ("#", "\x00", " ", "\t", "\r", "\n")):
        raise Denied("unsafe characters in the request target", 400)
    path, _, query = target.partition("?")
    # The query is percent-decoded by parse_qsl (the CLI encodes `filters`);
    # the path never needs it: refs, names and image references are plain.
    if any(c in path for c in ("%", "\\")):
        raise Denied("encoded or unsafe characters in the request path", 400)
    if "//" in path:
        raise Denied("empty path segment", 400)
    segs = path.split("/")[1:]
    if any(s in (".", "..") for s in segs):
        raise Denied("dot segment in path", 400)
    return path, query


def _query(query: str, allowed: Tuple[str, ...]) -> List[Tuple[str, str]]:
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=bool(query))
    except ValueError:
        raise Denied("malformed query string", 400) from None
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise Denied("duplicate query parameter", 400)
    bad = [k for k in keys if k not in allowed]
    if bad:
        raise Denied(f"query parameter not allowed: {bad[0]}")
    return pairs


_CONTAINER_OPS = {
    # (method, suffix): allowed query keys
    ("POST", "/start"): (),
    ("POST", "/attach"): ("stream", "stdin", "stdout", "stderr", "logs", "detachKeys"),
    ("POST", "/wait"): ("condition",),
    ("POST", "/kill"): ("signal",),
    ("POST", "/resize"): ("h", "w"),
    ("POST", "/pause"): (),            # the runner freezes a sandbox while it reads its git state
    ("POST", "/unpause"): (),
    ("GET", "/json"): ("size",),
    ("GET", "/logs"): ("stdout", "stderr", "follow", "tail", "timestamps", "since", "until"),
    ("DELETE", ""): ("force", "v"),
}


def route(method: str, target: str, cfg: Config) -> Route:
    """Decide what to do with `method target`; raises Denied."""
    raw_path, query = split_target(target)
    m = _VERSION.match(raw_path)
    prefix = m.group(0) if m else ""
    path = raw_path[len(prefix):]

    if path == "/_ping" and method in ("GET", "HEAD"):
        _query(query, ())
        return Route("forward", raw_path)
    if path == "/version" and method == "GET":
        _query(query, ())
        return Route("forward", raw_path)

    if path == "/containers/create":
        if method != "POST":
            raise Denied("method not allowed")
        pairs = _query(query, ("name", "platform"))
        name = dict(pairs).get("name")
        if name is not None and not _NAME.match(name):
            raise Denied("invalid container name")
        # A container name is also its DNS name on the shared sandbox network:
        # `code-egress` / `eri-brain-api` must never be claimable by a create.
        if name is not None and cfg.name_prefixes and not any(
                name.lstrip("/").startswith(pfx) and len(name.lstrip("/")) > len(pfx)
                for pfx in cfg.name_prefixes):
            raise Denied("container name must start with " + " or ".join(cfg.name_prefixes))
        return Route("create", raw_path, query)

    if path == "/containers/json":
        if method != "GET":
            raise Denied("method not allowed")
        pairs = _query(query, ("all", "filters", "limit", "size"))
        q = dict(pairs)
        try:
            filters = json.loads(q.get("filters") or "{}")
        except ValueError:
            raise Denied("malformed filters", 400) from None
        if not isinstance(filters, dict):
            raise Denied("malformed filters", 400)
        labels = filters.get("label") or []
        if isinstance(labels, dict):          # old map form {"k=v": true}
            labels = [k for k, v in labels.items() if v]
        if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
            raise Denied("malformed label filter", 400)
        if cfg.label not in labels and not any(x.startswith(cfg.label + "=") for x in labels):
            labels = labels + [cfg.label]     # filters are ANDed: only labelled containers
        filters["label"] = labels
        q["filters"] = json.dumps(filters, separators=(",", ":"))
        return Route("list", raw_path, urlencode(q))

    if path.startswith("/containers/"):
        rest = path[len("/containers/"):]
        ref, _, sub = rest.partition("/")
        suffix = "/" + sub if sub else ""
        if not _REF.match(ref) or "/" in sub:
            raise Denied("invalid container reference", 400)
        allowed = _CONTAINER_OPS.get((method, suffix))
        if allowed is None:
            raise Denied(f"container operation not allowed: {method} {suffix or '/'}")
        _query(query, allowed)
        return Route("labelled", raw_path, query, container=ref, suffix=suffix,
                     upgrade=suffix == "/attach", extra={"prefix": prefix})

    if path.startswith("/networks/") and method == "GET":
        name = path[len("/networks/"):]
        _query(query, ("verbose", "scope"))
        if name not in [n for n in cfg.networks if n != "none"]:
            raise Denied("network not allowed")
        return Route("forward", raw_path, query)

    if path.startswith("/images/") and path.endswith("/json") and method == "GET":
        ref = path[len("/images/"):-len("/json")]
        _query(query, ())
        if not image_allowed(ref, cfg):
            raise Denied("image not allowed")
        return Route("forward", raw_path)

    raise Denied(f"endpoint not allowed: {method} {path}")


# ── container create ────────────────────────────────────────────────────────

def image_allowed(image: Any, cfg: Config) -> bool:
    if not isinstance(image, str) or not image or any(c.isspace() for c in image):
        return False
    for entry in cfg.images:
        if entry.endswith((":", "@")):
            if image.startswith(entry) and len(image) > len(entry) and "/" not in image[len(entry):]:
                return True
        elif image == entry:
            return True
    return False


def _empty(v: Any) -> bool:
    """Absent/zero/empty, recursively (the CLI sends many zero-valued fields)."""
    if v is None or v is False or v == "" or v == 0:
        return True
    if isinstance(v, list):
        return all(_empty(x) for x in v)
    if isinstance(v, dict):
        return not v        # a map with keys is never empty: {"/data": {}} declares a volume
    return False


def _int(v: Any, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise Denied(f"{what} must be an integer")
    return v


def check_user(user: Any) -> None:
    if not isinstance(user, str) or not user:
        raise Denied("User is required (numeric uid:gid, not root)")
    m = _NUM_USER.match(user)
    if not m:
        raise Denied("User must be numeric uid[:gid]")
    if int(m.group(1)) == 0 or (m.group(2) is not None and int(m.group(2)) == 0):
        raise Denied("User must not be root")


def _clean_abs(p: str, what: str) -> str:
    if not isinstance(p, str) or not p.startswith("/"):
        raise Denied(f"{what} must be an absolute path")
    if "\x00" in p or "//" in p or (p != "/" and p.endswith("/")):
        raise Denied(f"{what} is not a canonical path")
    if any(s in (".", "..") for s in p.split("/")[1:]):
        raise Denied(f"{what} contains a dot segment")
    return p


# tmpfs mount options: Docker's default for a tmpfs is rw,noexec,nosuid,nodev, and the options string is passed to
# the kernel, so anything that LOOSENS it (`exec`, `suid`, `dev`) or that the proxy does not know is refused.
# `size` is bounded by the memory ceiling (all the tmpfs of one container together).
_TMPFS_FLAGS = frozenset({"rw", "ro", "noexec", "nosuid", "nodev", "noatime", "relatime"})
_TMPFS_NUM = re.compile(r"^(uid|gid|nr_inodes)=\d{1,10}$")
_TMPFS_MODE = re.compile(r"^mode=[0-7]{3,4}$")
_TMPFS_SIZE = re.compile(r"^size=(\d+)([kmg]?)$", re.IGNORECASE)
_TMPFS_UNITS = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}


def check_tmpfs_options(opts: str, cfg: Config) -> int:
    """Validate one tmpfs option string; returns its `size` in bytes (0 when absent)."""
    size = 0
    for tok in [t.strip() for t in opts.split(",")] if opts.strip() else []:
        m = _TMPFS_SIZE.match(tok)
        if m:
            size = int(m.group(1)) * _TMPFS_UNITS[m.group(2).lower()]
            if size <= 0:
                raise Denied("tmpfs size must be positive (0 means unlimited to the kernel)")
            if size > cfg.max_memory:
                raise Denied("tmpfs size over the memory limit")
        elif tok.lower().startswith("nr_inodes=") and int(tok.split("=", 1)[1] or 0) == 0:
            raise Denied("tmpfs nr_inodes must be positive (0 means unlimited to the kernel)")
        elif tok.lower() in _TMPFS_FLAGS or _TMPFS_NUM.match(tok) or _TMPFS_MODE.match(tok):
            continue
        else:
            raise Denied(f"tmpfs option not allowed: {tok[:40]}")
    return size


def check_tmpfs(v: Any, cfg: Config) -> None:
    if not (isinstance(v, dict) and all(
            isinstance(k, str) and isinstance(o, str) and _clean_abs(k, "tmpfs path") and k != "/"
            for k, o in v.items())):
        raise Denied("invalid Tmpfs")
    total = sum(check_tmpfs_options(o, cfg) for o in v.values())
    if total > cfg.max_memory:
        raise Denied("tmpfs sizes together over the memory limit")


def check_bind_source(src: str, cfg: Config) -> None:
    """A host directory strictly below a bind root, canonical (realpath equal:
    no symlink anywhere on the path), existing, not forbidden."""
    _clean_abs(src, "bind source")
    if forbidden(src):
        raise Denied(f"bind source is a forbidden host path: {src}")
    if not any(src.startswith(r + "/") for r in cfg.bind_roots):
        raise Denied(f"bind source outside the allowed roots: {src}")
    if os.path.realpath(src) != src:
        raise Denied(f"bind source is not canonical (symlink): {src}")
    if not os.path.isdir(src):
        raise Denied(f"bind source is not an existing directory: {src}")


def _is_git_admin(src: str) -> bool:
    """`<repo>/.git/worktrees/<name>`: a worktree's admin dir (index, HEAD),
    which the sandbox must be able to write."""
    parts = src.split("/")
    return len(parts) >= 4 and parts[-3].lower() == ".git" and parts[-2] == "worktrees" \
        and bool(parts[-1]) and ".git" not in [x.lower() for x in parts[:-3]]


def check_bind(spec: Any, cfg: Config) -> None:
    if not isinstance(spec, str):
        raise Denied("bind must be a string")
    parts = spec.split(":")
    if len(parts) not in (2, 3):
        raise Denied(f"bind must be src:dst[:mode]: {spec}")
    src, dst = parts[0], parts[1]
    opts = parts[2].split(",") if len(parts) == 3 else []
    if any(o not in ("ro", "rw") for o in opts) or len(opts) > 1:
        raise Denied(f"bind options other than ro/rw are not allowed: {spec}")
    readonly = opts == ["ro"]
    check_bind_source(src, cfg)
    _clean_abs(dst, "bind destination")
    if dst == "/":
        raise Denied("bind destination cannot be /")
    if ".git" in [x.lower() for x in src.split("/")] and not readonly and not _is_git_admin(src):
        raise Denied(f"a repository's .git may only be mounted read-only: {src}")
    # the destination counts too: a writable bind laid over a `.git` path inside the container would replace the
    # repository's metadata there, whatever the source is called
    if ".git" in [x.lower() for x in dst.split("/")] and not readonly and not _is_git_admin(dst):
        raise Denied(f"a writable bind may not be placed on a .git path: {dst}")


def check_security_opts(opts: Any) -> None:
    if not isinstance(opts, list) or not all(isinstance(x, str) for x in opts):
        raise Denied("SecurityOpt must be a list of strings")
    nnp = False
    for o in opts:
        norm = o.replace("=", ":").strip().lower()
        if norm in ("no-new-privileges", "no-new-privileges:true"):
            nnp = True
            continue
        raise Denied(f"security option not allowed: {o}")
    if not nnp:
        raise Denied("SecurityOpt must include no-new-privileges")


# Isolated mode: the only ulimits a sandbox may set, with their ceilings (soft and hard). All of them LOWER what the
# process can do; -1 (unlimited) and anything unknown is refused.
_ULIMIT_CAPS = {"nofile": 1024, "core": 0, "fsize": 64 * 1024 * 1024}


def check_ulimits(v: Any) -> None:
    if not isinstance(v, list):
        raise Denied("Ulimits must be a list")
    for u in v:
        if not isinstance(u, dict) or set(u) - {"Name", "Soft", "Hard"}:
            raise Denied("invalid ulimit entry")
        name = u.get("Name")
        if name not in _ULIMIT_CAPS:
            raise Denied(f"ulimit not allowed: {str(name)[:30]}")
        for k in ("Soft", "Hard"):
            n = _int(u.get(k), f"ulimit {name} {k}")
            if not 0 <= n <= _ULIMIT_CAPS[name]:
                raise Denied(f"ulimit {name} {k} out of range")


def _check_host_config(hc: Any, cfg: Config) -> None:
    if not isinstance(hc, dict):
        raise Denied("HostConfig is required")

    # [] here would REPLACE Docker's default masked /proc paths, i.e. unmask them.
    for k in ("MaskedPaths", "ReadonlyPaths"):
        if hc.get(k) is not None:
            raise Denied(f"{k} may not be set")

    def need(cond: bool, msg: str) -> None:
        if not cond:
            raise Denied(msg)

    validators = {
        "Binds": lambda v: [check_bind(b, cfg) for b in (v or [])] if isinstance(v, list)
        else need(False, "Binds must be a list"),
        "Tmpfs": lambda v: check_tmpfs(v, cfg),
        "NetworkMode": lambda v: need(v in cfg.networks or v == "none", f"network not allowed: {v}"),
        "CapDrop": lambda v: None,          # checked below (must contain ALL)
        "SecurityOpt": lambda v: None,      # checked below
        "ReadonlyRootfs": lambda v: None,   # checked below
        "Memory": lambda v: None, "MemorySwap": lambda v: None,
        "NanoCpus": lambda v: None, "PidsLimit": lambda v: None,
        "AutoRemove": lambda v: need(isinstance(v, bool), "AutoRemove must be a boolean"),
        "Init": lambda v: need(isinstance(v, bool), "Init must be a boolean"),
        "RestartPolicy": lambda v: need(isinstance(v, dict) and v.get("Name", "") in ("", "no")
                                        and not v.get("MaximumRetryCount"), "restart policy not allowed"),
        "LogConfig": lambda v: need(isinstance(v, dict) and v.get("Type", "") in ("", "json-file", "local")
                                    and _empty(v.get("Config")), "log driver not allowed"),
        "ConsoleSize": lambda v: need(isinstance(v, list) and len(v) == 2
                                      and all(isinstance(x, int) and 0 <= x < 10000 for x in v),
                                      "invalid ConsoleSize"),
        "ShmSize": lambda v: need(isinstance(v, int) and 0 <= v <= cfg.max_memory, "ShmSize over the limit"),
        "OomScoreAdj": lambda v: need(isinstance(v, int) and 0 <= v <= 1000, "OomScoreAdj must be 0..1000"),
        "MemorySwappiness": lambda v: need(isinstance(v, int) and -1 <= v <= 100, "invalid MemorySwappiness"),
        "CpuShares": lambda v: need(isinstance(v, int) and 0 <= v <= 1024, "CpuShares over 1024"),
        "IpcMode": lambda v: need(v in ("private", "none", "shareable"), f"IpcMode not allowed: {v}"),
        "CgroupnsMode": lambda v: need(v == "private", f"CgroupnsMode not allowed: {v}"),
        "Isolation": lambda v: need(v == "default", f"Isolation not allowed: {v}"),
        "Runtime": lambda v: need(v == "runc", f"runtime not allowed: {v}"),
        "ContainerIDFile": lambda v: None,  # client side only
    }
    if cfg.dns:      # without DOCKER_PROXY_DNS the key stays «not allowed», like any unknown one
        validators["Dns"] = lambda v: need(isinstance(v, list) and len(v) == 1 and v[0] in cfg.dns,
                                           "Dns must be exactly one configured address")
    if cfg.isolated:
        # No bind mount at all, whatever the roots; Ulimits only to LOWER what the sandbox may do.
        validators["Binds"] = lambda v: need(False, "bind mounts are not allowed (isolated mode)")
        validators["Ulimits"] = check_ulimits
    for k, v in hc.items():
        if _empty(v):
            continue
        fn = validators.get(k)
        if fn is None:
            raise Denied(f"HostConfig.{k} is not allowed")
        fn(v)

    # Positive requirements.
    if hc.get("Privileged"):
        raise Denied("privileged containers are not allowed")
    cap_drop = hc.get("CapDrop") or []
    if not isinstance(cap_drop, list) or "ALL" not in [str(c).upper() for c in cap_drop]:
        raise Denied("CapDrop must include ALL")
    check_security_opts(hc.get("SecurityOpt") or [])
    if hc.get("ReadonlyRootfs") is not True:
        raise Denied("ReadonlyRootfs must be true")
    mem = _int(hc.get("Memory", 0), "Memory")
    if not 0 < mem <= cfg.max_memory:
        raise Denied("Memory limit missing or over the maximum")
    swap = _int(hc.get("MemorySwap", 0), "MemorySwap")
    if swap not in (0, mem):
        raise Denied("MemorySwap must equal Memory (no swap)")
    pids = _int(hc.get("PidsLimit") or 0, "PidsLimit")
    if not 0 < pids <= cfg.max_pids:
        raise Denied("PidsLimit missing or over the maximum")
    cpus = _int(hc.get("NanoCpus", 0), "NanoCpus")
    if not 0 < cpus <= cfg.max_nano_cpus:
        raise Denied("NanoCpus limit missing or over the maximum")
    if hc.get("NetworkMode") not in [n for n in cfg.networks] + ["none"]:
        raise Denied("NetworkMode must be the sandbox network or none")


# the interpreter / loader hooks a caller could use to run other code from the image
_ISOLATED_BAD_ENV = re.compile(r"^(LD_|PYTHON|GCONV_PATH$|LOCPATH$|NLSPATH$|MALLOC_)", re.I)

_CONFIG_FIELDS = {
    "Hostname", "Domainname", "User", "AttachStdin", "AttachStdout", "AttachStderr", "Tty",
    "OpenStdin", "StdinOnce", "Env", "Cmd", "Image", "WorkingDir", "Entrypoint", "Labels",
    "StopSignal", "StopTimeout", "ArgsEscaped", "NetworkDisabled", "Shell", "Healthcheck",
    "HostConfig", "NetworkingConfig",
}


def check_create(body: Any, cfg: Config) -> None:
    """Validate a POST /containers/create body; raises Denied."""
    if not isinstance(body, dict):
        raise Denied("create body must be a JSON object", 400)
    for k, v in body.items():
        if k not in _CONFIG_FIELDS and not _empty(v):
            raise Denied(f"container config field not allowed: {k}")
    if not image_allowed(body.get("Image"), cfg):
        raise Denied(f"image not allowed: {body.get('Image')!r}")
    check_user(body.get("User"))
    for k in ("Hostname", "Domainname"):
        if not _empty(body.get(k)):
            raise Denied(f"{k} may not be set")
    labels = body.get("Labels") or {}
    if not isinstance(labels, dict) or not isinstance(labels.get(cfg.label), str) or not labels[cfg.label]:
        raise Denied(f"label {cfg.label} is required")
    for k in ("Env", "Cmd", "Entrypoint", "Shell"):
        v = body.get(k)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            raise Denied(f"{k} must be a list of strings")
    if cfg.isolated:
        for e in body.get("Env") or []:
            if _ISOLATED_BAD_ENV.match(e.split("=", 1)[0]):
                raise Denied("environment variable not allowed in the isolated sandbox")
        for k in ("WorkingDir", "Healthcheck", "StopSignal"):
            if not _empty(body.get(k)):
                raise Denied(f"{k} may not be set in the isolated sandbox")
        argv = list(body.get("Entrypoint") or []) + list(body.get("Cmd") or [])
        if tuple(argv) != cfg.pinned_argv:
            raise Denied("the sandbox image may only run its pinned command")
    _check_host_config(body.get("HostConfig"), cfg)
    net = body["HostConfig"].get("NetworkMode")
    check_networking(body.get("NetworkingConfig"), net)


def check_networking(nc: Any, net: Any) -> None:
    """NetworkingConfig is network IDENTITY (who this container is on the
    sandbox network): the docker CLI sends `{"EndpointsConfig": {}}` for
    `--network <n>` (recorded, tests/fixtures/recorded_create.json), so nothing
    but that is accepted: no Aliases / DNSNames (a sandbox answering to
    `code-egress` would receive the other sandboxes' LLM traffic and tokens),
    no IPAMConfig / Links / MacAddress / DriverOpts. Every endpoint field must be
    empty, whatever the Docker version adds to the struct."""
    if nc is None or nc == {}:
        return
    if not isinstance(nc, dict) or set(nc) - {"EndpointsConfig"}:
        raise Denied("NetworkingConfig may only carry EndpointsConfig")
    eps = nc.get("EndpointsConfig") or {}
    if not isinstance(eps, dict) or any(k != net for k in eps):
        raise Denied("NetworkingConfig may only name the container's own network")
    for ep in eps.values():
        if ep is None:
            continue
        if not isinstance(ep, dict):
            raise Denied("invalid endpoint config")
        for k, v in ep.items():
            if not _empty(v):
                raise Denied(f"endpoint field not allowed: {k} (network aliases and addresses are not "
                             "settable by a sandbox)")


def check_start(info: Any, cfg: Config) -> None:
    """Re-validate a created container's mounts when it is STARTED.

    `check_bind_source` ran on the create body; between `create` and `start`
    (seconds: the CLI attaches in between) whoever can write a bind root could
    swap a directory for a symlink, and the daemon follows it when it mounts.
    `docker inspect` hands back the Binds as created; checking them again
    (still canonical, still real directories below the roots) closes that gap
    down to the inspect-to-start round trip (milliseconds). It cannot close it
    completely: the daemon resolves the path itself at start. See SPEC (ERI
    Code, residual risks)."""
    if not isinstance(info, dict):
        raise Denied("container inspect without a body")
    hc = info.get("HostConfig") or {}
    if not isinstance(hc, dict):
        raise Denied("container inspect without HostConfig")
    if hc.get("Privileged"):
        raise Denied("privileged container")
    binds = hc.get("Binds") or []
    if not isinstance(binds, list):
        raise Denied("Binds must be a list")
    for b in binds:
        check_bind(b, cfg)
    for m in info.get("Mounts") or []:
        if isinstance(m, dict) and m.get("Type") == "bind":
            check_bind_source(m.get("Source") or "", cfg)


def labelled(inspect: Any, cfg: Config) -> bool:
    """True when a container inspect result carries the managed label."""
    try:
        labels = inspect["Config"]["Labels"] or {}
    except (KeyError, TypeError):
        return False
    return isinstance(labels, dict) and bool(labels.get(cfg.label))
