# SPDX-License-Identifier: AGPL-3.0-only
"""Safety rails of the build job: it is a guest on a shared server (SPEC 781, first-build rules).

It stops, at the next checkpoint and cleanly (exit 75, resume later), when the host load is high, when GPU 0 is short of memory
or does not answer, or when its own GPU time budget is spent; it runs one stream at a time (a lock); it never writes on a FUSE share.
"""
from __future__ import annotations

import fcntl
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

LOAD_MAX = 40.0
GPU_MIN_FREE_MIB = 2048


def loadavg1(path: str = "/proc/loadavg") -> float:
    try:
        return float(open(path).read().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def gpu_free_mib(index: int = 0, run: Callable = subprocess.run, timeout: float = 10.0) -> Optional[int]:
    """Free MiB on GPU `index`; None when there is no nvidia-smi (a CPU-only box), -1 when it hangs or fails (treated as 'not safe')."""
    try:
        r = run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits", "-i", str(index)],
                capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return None
    except (subprocess.TimeoutExpired, OSError):
        return -1
    if r.returncode != 0:
        return -1
    try:
        return int(r.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return -1


class Guard:
    """`reason()` is None while it is fine to go on, else why to stop. The GPU is only asked every `every` seconds."""

    def __init__(self, *, load_max: float = LOAD_MAX, gpu_min_free: int = GPU_MIN_FREE_MIB, check_gpu: bool = True,
                 max_gpu_seconds: Optional[float] = None, gpu_seconds: Callable[[], float] = lambda: 0.0, every: float = 15.0,
                 load: Callable[[], float] = loadavg1, gpu: Callable[[], Optional[int]] = gpu_free_mib,
                 clock: Callable[[], float] = time.monotonic):
        self.load_max, self.gpu_min_free, self.check_gpu = load_max, gpu_min_free, check_gpu
        self.max_gpu_seconds, self.gpu_seconds, self.every = max_gpu_seconds, gpu_seconds, every
        self.load, self.gpu, self.clock = load, gpu, clock
        self._last = -1e9
        self._cached: Optional[str] = None

    def reason(self) -> Optional[str]:
        if self.max_gpu_seconds is not None and self.gpu_seconds() >= self.max_gpu_seconds:
            return f"GPU time budget spent ({self.max_gpu_seconds / 60:.0f} min)"
        now = self.clock()
        if now - self._last < self.every:
            return self._cached
        self._last = now
        self._cached = None
        ld = self.load()
        if ld > self.load_max:
            self._cached = f"host load {ld:.0f} is above {self.load_max:.0f}"
        elif self.check_gpu:
            free = self.gpu()
            if free is not None and free < self.gpu_min_free:
                self._cached = ("nvidia-smi did not answer" if free < 0 else f"GPU 0 has {free} MiB free, below {self.gpu_min_free}")
        return self._cached


class AlreadyRunning(RuntimeError):
    pass


def single_stream(directory: str | Path):
    """Hold an exclusive lock for the life of the process (return value must be kept alive); raises if another build runs."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / ".docs-build.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise AlreadyRunning(f"another docs build is running on {d}")
    return f


def refuse_fuse(path: str | Path, mounts: str = "/proc/mounts") -> None:
    """Writes go to a local disk: refuse a FUSE share (Unraid /mnt/user is `shfs`; two freezes came from heavy I/O there)."""
    p = str(Path(path).resolve())
    best, kind = "", ""
    try:
        for ln in open(mounts):
            parts = ln.split()
            if len(parts) < 3:
                continue
            mnt, fs = parts[1], parts[2]
            if (p == mnt or p.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
                best, kind = mnt, fs
    except OSError:
        return
    if kind.startswith("fuse") or kind == "shfs":
        raise RuntimeError(f"{path} is on a FUSE share ({kind} at {best}): write on a local disk")
