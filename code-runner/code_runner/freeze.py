# SPDX-License-Identifier: MPL-2.0
"""Freeze a session's sandbox while the runner reads its git state.

The runner checks a repository's config (drivers, transport settings, layout)
and then starts git. While the sandbox is running it could change the config
between the two steps. For the host-side git calls made DURING a turn
(directory listing, diff, loop-guard fingerprint, folder status), the
sandbox container is paused (`docker pause`: its processes are frozen, nothing
is killed) for the duration of the call and always unpaused afterwards.

Best effort by design: with no running sandbox for the path it does nothing,
and a pause that fails (container gone, an older proxy that does not allow
it) is logged and skipped, so the call proceeds as before.
"""
from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import threading
from typing import Dict, Iterator, List, Optional, Sequence

from .config import settings

log = logging.getLogger("code_runner.freeze")

PAUSE_TIMEOUT_S = 5.0

_lock = threading.Lock()
_paths: Dict[str, List[str]] = {}       # container name -> real paths its mounts cover
_holds: Dict[str, int] = {}             # container name -> nested freezes in progress


def docker(verb: str, name: str) -> bool:
    """`docker pause|unpause <name>`; True when it worked. Tests replace this."""
    try:
        r = subprocess.run([settings().docker_bin, verb, name], capture_output=True,
                           timeout=PAUSE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def register(name: str, paths: Sequence[Optional[str]]) -> None:
    """A sandbox container is running with these host paths mounted."""
    real = [os.path.realpath(p) for p in paths if p]
    with _lock:
        _paths[name] = real


def unregister(name: str) -> None:
    with _lock:
        _paths.pop(name, None)
        _holds.pop(name, None)


def _matching(path: str) -> List[str]:
    """Containers whose mounted paths include `path` or a folder above it."""
    real = os.path.realpath(path)
    with _lock:
        return sorted(n for n, ps in _paths.items()
                      if any(real == p or real.startswith(p.rstrip("/") + "/") for p in ps))


def _pause(name: str) -> bool:
    with _lock:
        if _holds.get(name):
            _holds[name] += 1
            return True
    if not docker("pause", name):
        log.warning("could not pause sandbox %s: git runs unfrozen", name)
        return False
    with _lock:
        _holds[name] = _holds.get(name, 0) + 1
    return True


def _unpause(name: str) -> None:
    with _lock:
        n = _holds.get(name, 0) - 1
        if n > 0:
            _holds[name] = n
            return
        _holds.pop(name, None)
    if not docker("unpause", name) and not docker("unpause", name):
        log.error("could not unpause sandbox %s", name)


@contextlib.contextmanager
def frozen(path: str) -> Iterator[bool]:
    """Pause the sandboxes that have `path` mounted while the block runs.
    Yields True when at least one was paused. Always unpauses (also on an
    exception); nested use of the same container is counted."""
    names = _matching(path) if path else []
    held: List[str] = []
    try:
        for n in names:
            if _pause(n):
                held.append(n)
        yield bool(held)
    finally:
        for n in reversed(held):
            _unpause(n)
