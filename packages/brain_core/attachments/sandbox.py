# SPDX-License-Identifier: MPL-2.0
"""Run ONE attachment in ONE throw-away container and return its single JSON line.

The container gets the bytes on stdin (no bind mount, no volume, nothing to write back to) and answers on
stdout; it has no network, a read-only root, a tiny tmpfs, an unprivileged user, no capabilities, and hard
CPU/RAM/PID/time/output limits. It is `--rm` and killed on timeout. The Docker endpoint is the one in
`DOCKER_HOST`; point it at a restricted proxy, never at the raw socket of a service the agent can reach.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Protocol

from .body import Body
from .policy import Limits


class Runner(Protocol):
    def run(self, name: str, data: bytes, limits: Optional[Limits] = None) -> bytes: ...


class SandboxError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class DockerSandbox:
    image: str
    docker_bin: str = "docker"
    memory: str = "512m"
    cpus: str = "1"
    pids: int = 64
    timeout_s: float = 40.0
    tmpfs_size: str = "32m"
    uid: int = 65532
    label: str = "eri.attachment.sandbox=1"
    limits: Limits = Limits()

    def argv(self, container_name: str, limits: Optional[Limits] = None) -> List[str]:
        lim = limits or self.limits
        return [
            self.docker_bin, "run", "--rm", "-i", "--name", container_name, "--label", self.label,
            "--network", "none",
            "--read-only", "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size={self.tmpfs_size}",
            "--user", f"{self.uid}:{self.uid}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", self.memory, "--memory-swap", self.memory, "--cpus", self.cpus,
            "--pids-limit", str(self.pids),
            "--ulimit", "nofile=64:64", "--ulimit", "core=0", "--ulimit", "fsize=0",
            "--env", f"ATTACH_MAX_BYTES={lim.max_bytes}",
            "--env", f"ATTACH_MAX_TEXT_BYTES={lim.max_text_bytes}",
            "--env", f"ATTACH_MAX_TEXT_CHARS={lim.max_text_chars}",
            "--env", f"ATTACH_MAX_PDF_PAGES={lim.max_pdf_pages}",
            "--env", f"ATTACH_MAX_IMAGE_PIXELS={lim.max_image_pixels}",
            *(["--env", "ATTACH_ALLOW_OFFICE=1"] if lim.allow_office else []),
            "--entrypoint", "python",
            self.image, "-m", "brain_core.attachments.worker",
        ]

    # `Pipeline` hands a `Body` (spool file) to a runner that says it can stream one; other runners get bytes.
    accepts_body = True

    def run(self, name: str, data: "bytes | Body", limits: Optional[Limits] = None) -> bytes:
        cname = f"eri-attach-{secrets.token_hex(6)}"
        header = json.dumps({"v": 1, "name": name}).encode() + b"\n"
        body = data if isinstance(data, Body) else Body.from_bytes(data)
        cap = self.limits.max_output_bytes + 1
        p = subprocess.Popen(self.argv(cname, limits), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, close_fds=True)

        def feed() -> None:
            try:                                     # header, then the body in pieces: never one joined copy
                p.stdin.write(header)
                for chunk in body.chunks():
                    p.stdin.write(chunk)
                p.stdin.close()
            except (BrokenPipeError, OSError, ValueError):   # the container may exit before reading everything
                pass                                             # (ValueError: the spool was closed after a kill)

        out = bytearray()

        def drain() -> None:
            while len(out) < cap:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    return
                out.extend(chunk[:cap - len(out)])

        threading.Thread(target=feed, daemon=True).start()
        t = threading.Thread(target=drain, daemon=True)
        t.start()
        t.join(self.timeout_s)
        if t.is_alive() or len(out) >= cap:
            reason = "timeout" if t.is_alive() else "output_too_large"
            self._kill(cname)
            p.kill()
            p.wait(5)
            raise SandboxError(reason)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            self._kill(cname)
            p.kill()
            raise SandboxError("timeout") from None
        if p.returncode != 0 or not out:
            raise SandboxError("sandbox_failed")
        return bytes(out)

    def _kill(self, cname: str) -> None:
        """Force-remove the container whatever its state. Twice, because killing the docker CLI can race the
        daemon: a create already in flight leaves a `Created` container that `--rm` never removes."""
        for delay in (0, 0.6):
            time.sleep(delay)
            try:
                subprocess.run([self.docker_bin, "rm", "-f", cname], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=20, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def sweep(self) -> int:
        """Remove sandbox containers left in a dead state (crash, restart of the gate). Returns how many."""
        try:
            ids = subprocess.run(
                [self.docker_bin, "ps", "-aq", "--filter", f"label={self.label}", "--filter", "status=created",
                 "--filter", "status=exited", "--filter", "status=dead"],
                capture_output=True, text=True, timeout=20, check=False).stdout.split()
            if ids:
                subprocess.run([self.docker_bin, "rm", "-f", *ids], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=60, check=False)
            return len(ids)
        except (OSError, subprocess.TimeoutExpired):
            return 0
