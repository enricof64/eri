# SPDX-License-Identifier: MPL-2.0
"""Configuration from environment variables (read once at startup).

Nothing about a particular host is baked in: images, networks, bind roots and
limits are all configured. Missing mandatory settings make the proxy refuse to
start (fail closed) rather than fall back to something permissive.
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import hostplatform

_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)b?\s*$", re.IGNORECASE)
_UNITS = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}

# Host paths that may never be bind-mounted, nor contain a bind root. Compared
# case-insensitively (a vfat /boot does not care about case). Core paths + the
# host platform profile (ERI_HOST_PLATFORM, apps/eri-cli/core/policy/platforms.json;
# e.g. Unraid's FUSE user share).
FORBIDDEN_PATHS: Tuple[str, ...] = hostplatform.BIND_FORBIDDEN


def parse_size(text: str) -> int:
    """'6g' -> bytes. Raises ValueError on garbage."""
    m = _SIZE.match(text or "")
    if not m:
        raise ValueError(f"invalid size: {text!r}")
    return int(float(m.group(1)) * _UNITS[m.group(2).lower()])


def _csv(value: str) -> List[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


@dataclass(frozen=True)
class Config:
    listen: str = "unix:///run/docker-proxy/docker.sock"
    upstream: str = "/var/run/docker.sock"
    socket_mode: int = 0o660
    socket_gid: Optional[int] = None
    # Image references allowed in a create. An entry ending in ':' or '@' is a
    # prefix (a repository with any tag / any digest); otherwise exact match.
    images: Tuple[str, ...] = ()
    # NetworkMode values allowed in a create. "none" is always acceptable.
    networks: Tuple[str, ...] = ("code-sandbox",)
    # Host directories under which bind mounts are allowed (strictly below).
    bind_roots: Tuple[str, ...] = ()
    # DNS server addresses a create may name (`--dns`): exactly one of these, or none. Empty = `Dns` is refused.
    # Used to point a sandbox at the egress gateway's DNS forwarder (docs/dev/eri-code-egress-gateway.md).
    dns: Tuple[str, ...] = ()
    label: str = "eri.code.session"
    max_memory: int = 8 * 1024 ** 3
    max_pids: int = 1024
    max_nano_cpus: int = 8 * 10 ** 9
    max_body: int = 1024 * 1024
    max_connections: int = 64
    log_allowed: bool = False
    # A container's name is its DNS name on the sandbox network: creates may only
    # use these prefixes (code_runner: sandbox `eri-code-`, py workers `eri-py-`,
    # maps jobs `eri-maps-`). Empty = any name (not recommended).
    name_prefixes: Tuple[str, ...] = ("eri-code-", "eri-py-", "eri-maps-")
    # Slow-client deadlines (seconds): request head, body, and the whole
    # request up to the forward (head + body + policy + label check).
    # Isolated mode (opt-in, attachment sandbox): NO bind mounts and NetworkMode "none" only; Ulimits are accepted
    # but only nofile/core/fsize under small caps; when `pinned_argv` is set the container's Entrypoint+Cmd must
    # equal it exactly. The code-runner instance leaves this off and keeps refusing Ulimits.
    isolated: bool = False
    # Non-isolated instances can ask for the same digest pinning isolated mode always has: every image entry must
    # then be a digest reference (or image id), never a tag prefix.
    require_digest: bool = False
    pinned_argv: Tuple[str, ...] = ()
    head_timeout: float = 10.0
    body_timeout: float = 30.0
    request_timeout: float = 60.0
    max_headers: int = 100
    max_header_line: int = 8 * 1024

    @staticmethod
    def from_env(env: Optional[Dict[str, str]] = None) -> "Config":
        e = os.environ if env is None else env
        gid = e.get("DOCKER_PROXY_SOCKET_GID", "").strip()
        isolated = e.get("DOCKER_PROXY_ISOLATED", "") in ("1", "true", "yes")
        return Config(
            listen=e.get("DOCKER_PROXY_LISTEN", Config.listen),
            upstream=e.get("DOCKER_PROXY_UPSTREAM", Config.upstream),
            socket_mode=int(e.get("DOCKER_PROXY_SOCKET_MODE", "660"), 8),
            socket_gid=int(gid) if gid else None,
            images=tuple(_csv(e.get("DOCKER_PROXY_IMAGES", ""))),
            networks=tuple(_csv(e.get("DOCKER_PROXY_NETWORKS", "" if isolated else "code-sandbox"))),
            bind_roots=tuple(r.rstrip("/") for r in _csv(e.get("DOCKER_PROXY_BIND_ROOTS", ""))),
            dns=tuple(_csv(e.get("DOCKER_PROXY_DNS", ""))),
            label=e.get("DOCKER_PROXY_LABEL", Config.label).strip(),
            max_memory=parse_size(e.get("DOCKER_PROXY_MAX_MEMORY", "8g")),
            max_pids=int(e.get("DOCKER_PROXY_MAX_PIDS", "1024")),
            max_nano_cpus=int(float(e.get("DOCKER_PROXY_MAX_CPUS", "8")) * 10 ** 9),
            max_body=parse_size(e.get("DOCKER_PROXY_MAX_BODY", "1m")),
            max_connections=int(e.get("DOCKER_PROXY_MAX_CONNECTIONS", "64")),
            log_allowed=e.get("DOCKER_PROXY_LOG_ALLOWED", "") in ("1", "true", "yes"),
            name_prefixes=tuple(_csv(e.get("DOCKER_PROXY_NAME_PREFIXES", ",".join(Config.name_prefixes)))),
            isolated=isolated,
            require_digest=e.get("DOCKER_PROXY_REQUIRE_DIGEST", "") in ("1", "true", "yes"),
            pinned_argv=tuple(shlex.split(e.get("DOCKER_PROXY_PINNED_ARGV", ""))),
            head_timeout=float(e.get("DOCKER_PROXY_HEAD_TIMEOUT", Config.head_timeout)),
            body_timeout=float(e.get("DOCKER_PROXY_BODY_TIMEOUT", Config.body_timeout)),
            request_timeout=float(e.get("DOCKER_PROXY_REQUEST_TIMEOUT", Config.request_timeout)),
        )

    def problems(self) -> List[str]:
        """Why this configuration is unsafe or unusable ([] = fine)."""
        out: List[str] = []
        if not self.images:
            out.append("DOCKER_PROXY_IMAGES is empty")
        for img in self.images:
            if img in (":", "@") or img.startswith((":", "@")):
                out.append(f"image entry without a repository: {img!r}")
        if self.require_digest and not self.isolated:
            for img in self.images:
                if img.endswith((":", "@")) or ("@sha256:" not in img and not re.fullmatch(r"sha256:[0-9a-f]{64}", img)):
                    out.append(f"DOCKER_PROXY_REQUIRE_DIGEST needs images pinned by digest (or image id): {img!r}")
        if self.isolated:
            if self.bind_roots:
                out.append("isolated mode takes no bind roots (it allows no bind mount at all)")
            for img in self.images:
                if img.endswith((":", "@")) or ("@sha256:" not in img and not re.fullmatch(r"sha256:[0-9a-f]{64}", img)):
                    out.append(f"isolated mode needs the image pinned by digest (or image id), not a prefix or a tag: {img!r}")
            if [n for n in self.networks if n != "none"]:
                out.append("isolated mode takes no networks (NetworkMode none only)")
        else:
            if not self.bind_roots:
                out.append("DOCKER_PROXY_BIND_ROOTS is empty")
            for root in self.bind_roots:
                if not root.startswith("/") or root in ("", "/"):
                    out.append(f"bind root must be an absolute path other than /: {root!r}")
                    continue
                if forbidden(root):
                    out.append(f"bind root under a forbidden host path: {root!r}")
                if os.path.realpath(root) != root:
                    out.append(f"bind root is not a canonical path (symlink?): {root!r}")
                if not os.path.isdir(root):
                    out.append(f"bind root not visible to the proxy (mount it read-only at the same path): {root!r}")
        if not self.label or "=" in self.label:
            out.append("DOCKER_PROXY_LABEL is empty or contains '='")
        if not self.isolated:
            if not [n for n in self.networks if n != "none"]:
                out.append("DOCKER_PROXY_NETWORKS has no sandbox network")
            for n in self.networks:
                if n in ("host", "bridge", "default") or n.startswith("container:"):
                    out.append(f"network not allowed for sandboxes: {n!r}")
        elif not self.pinned_argv:
            out.append("isolated mode needs DOCKER_PROXY_PINNED_ARGV (the only command the sandbox image may run)")
        if min(self.head_timeout, self.body_timeout, self.request_timeout) <= 0:
            out.append("timeouts must be positive")
        if self.max_memory <= 0 or self.max_pids <= 0 or self.max_nano_cpus <= 0:
            out.append("limits must be positive")
        return out


def forbidden(path: str) -> bool:
    """True when `path` is `/`, a forbidden host path or below one, or names a
    Docker socket. Case-insensitive."""
    p = path.lower().rstrip("/") or "/"
    if p == "/":
        return True
    if "docker.sock" in p or p.endswith(".sock"):
        return True
    return any(p == f or p.startswith(f + "/") for f in FORBIDDEN_PATHS)
