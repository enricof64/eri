# SPDX-License-Identifier: AGPL-3.0-only
"""Run an external converter (ffmpeg, ffprobe, libreoffice) on an UNTRUSTED file, bounded.

Why a helper: `asyncio.wait_for(proc.communicate(), timeout)` cancels the *wait* and leaves
the child running. A hostile or merely broken media file/office document then kept a
converter burning CPU after the ingest had already given up on it (and LibreOffice forks
`soffice.bin`, so killing only the parent is not enough). Here the child gets its own
session, and on timeout *or cancellation* the whole process group is killed and reaped.
"""

import asyncio
import contextlib
import os
import signal

#: Cap on what we keep of a converter's stdout/stderr (they are only used for log lines).
_MAX_CAPTURE = 1 << 20


async def run_bounded(args: list[str], timeout: float, *, env: dict | None = None,
                      cwd: str | None = None) -> tuple[int, bytes, bytes]:
    """Run `args` (no shell), return (returncode, stdout, stderr).

    Raises asyncio.TimeoutError (after killing and reaping the whole process group) or
    FileNotFoundError when the binary is missing. Stdin is /dev/null.
    """
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        env=env,
        cwd=cwd,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException:
        # timeout, cancellation, or anything else: never leave the child behind
        await _kill_and_reap(proc)
        raise
    return proc.returncode, (stdout or b"")[:_MAX_CAPTURE], (stderr or b"")[:_MAX_CAPTURE]


async def _kill_and_reap(proc) -> None:
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), timeout=10)
