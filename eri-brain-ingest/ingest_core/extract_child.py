# SPDX-License-Identifier: MPL-2.0
"""Text extraction in a child process with resource limits, so the resident ingest does not keep what it costs.

Why: the resident process extracted every file itself. A 10-million-character PDF, its page texts, an OCR pass,
three or four copies of a 150 MB download: Python's allocator keeps most of that heap after the file is done, and
it ends up in swap (measured on the live service after 36 h: 96 MiB anon + 187 MiB swap, against a 29 MiB import
floor). In a child the whole heap goes back to the system when the child exits, and the limits make a hostile or
broken file kill the child, never the service.

    parent (ingest)                          child (python -m ingest_core.extract_child)
      download to a temp file  ───path──▶     read the file, extract (pdfium, OCR via ocr-proxy, LibreOffice,
      content_hash streamed from the file      ffmpeg + STT for media), write the text next to the temp file
      ◀── {ok, chars, ocr_metadata, pdf_pages, rss_kb} ── one JSON line per request on stdout

The child serves INGEST_EXTRACT_CHILD_FILES requests (default 1: the memory goes back after every file), then
exits; it is also replaced when its RSS passes INGEST_EXTRACT_RECYCLE_MB. Limits, applied in the child before it
imports anything: RLIMIT_AS (INGEST_EXTRACT_MAX_MB, inherited by LibreOffice/ffmpeg too), RLIMIT_CPU
(INGEST_EXTRACT_CPU_S), and a wall-clock timeout per file enforced by the parent (INGEST_EXTRACT_TIMEOUT_S), which
kills the child's whole process group.

`INGEST_EXTRACT_ISOLATION=inline` runs the extraction in-process as before (rollback, and the test suite).
"""

import asyncio
import contextlib
import json
import logging
import os
import resource
import signal
import sys

from ingest_core.config import OCR_METADATA, PDF_PAGES

log = logging.getLogger("ingest")

_MiB = 1024 * 1024


# read at import, like the rest of the configuration
ISOLATION = os.getenv("INGEST_EXTRACT_ISOLATION", "child").strip().lower() or "child"


def isolation() -> str:
    return ISOLATION


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)) or default)
    except ValueError:
        return default


def max_mb() -> int:
    return _int_env("INGEST_EXTRACT_MAX_MB", 2048)


def cpu_s() -> int:
    return _int_env("INGEST_EXTRACT_CPU_S", 7200)


def timeout_s() -> int:
    media = _int_env("MEDIA_TRANSCRIBE_TIMEOUT", 900)
    return _int_env("INGEST_EXTRACT_TIMEOUT_S", max(1800, media + 300))


def files_per_child() -> int:
    return max(1, _int_env("INGEST_EXTRACT_CHILD_FILES", 1))


def recycle_mb() -> int:
    return _int_env("INGEST_EXTRACT_RECYCLE_MB", 300)


class ExtractCrashed(RuntimeError):
    """The child died (limit hit, parser crash, timeout): the file is treated as an extraction failure."""


def _apply_limits() -> None:
    """In the child, first thing at startup (not between fork and exec in the parent, which has worker threads):
    memory and CPU ceilings, inherited by LibreOffice and ffmpeg. Its own process group comes from
    start_new_session."""
    mb = max_mb()
    if mb > 0:
        resource.setrlimit(resource.RLIMIT_AS, (mb * _MiB, mb * _MiB))
    cpu = cpu_s()
    if cpu > 0:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 30))


class ExtractWorker:
    """Parent side: one child at a time, started on demand, recycled, killed on timeout."""

    def __init__(self):
        self.proc = None
        self.served = 0

    async def _start(self):
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "ingest_core.extract_child",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=None,
            cwd=app_dir, start_new_session=True)
        self.served = 0

    async def close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:  # noqa: BLE001
                await self._kill(proc)

    @staticmethod
    async def _kill(proc):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=10)

    async def extract(self, path: str, fname: str, media: bool = False) -> dict:
        if self.proc is None or self.proc.returncode is not None:
            await self._start()
        req = json.dumps({"path": path, "fname": fname, "media": media}) + "\n"
        proc = self.proc
        try:
            proc.stdin.write(req.encode())
            await proc.stdin.drain()
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout_s())
        except asyncio.TimeoutError:
            self.proc = None
            await self._kill(proc)
            raise ExtractCrashed(f"extraction of '{fname}' took more than {timeout_s()} s: child killed")
        except (BrokenPipeError, ConnectionResetError) as e:
            self.proc = None
            await self._kill(proc)
            raise ExtractCrashed(f"extraction child gone before '{fname}' ({type(e).__name__})")
        if not line:
            self.proc = None
            rc = await proc.wait()
            raise ExtractCrashed(f"extraction child died on '{fname}' (exit {rc}: memory/CPU limit or crash)")
        reply = json.loads(line)
        self.served += 1
        if self.served >= files_per_child() or reply.get("rss_kb", 0) > recycle_mb() * 1024:
            await self.close()
        return reply


_worker = ExtractWorker()


async def extract_file(path: str, fname: str, media: bool = False) -> str:
    """Text of the file at `path` (a temp file the caller owns), extracted by the child; restores the side values
    (`OCR_METADATA`, `PDF_PAGES`) the callers read after `extract_text`, which a child cannot set for us."""
    out, pages_file = path + ".txt", path + ".pages"
    pages: list = []
    try:
        reply = await _worker.extract(path, fname, media)
        if reply.get("error"):
            # same outcome as in-process, where `extract_text` logs and returns ""
            log.warning(f"extract_text error for '{fname}': {reply['error']}")
            text = ""
        else:
            with open(out, encoding="utf-8", errors="surrogatepass") as f:
                text = f.read()
            with open(pages_file, encoding="utf-8", errors="surrogatepass") as f:
                pages = json.load(f)
    finally:
        for p in (out, pages_file):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
    OCR_METADATA.set(reply.get("ocr_metadata") or {})
    PDF_PAGES.set([tuple(p) for p in pages])
    return text


async def close() -> None:
    """End of a pass: no child left holding memory between cycles."""
    await _worker.close()


# ── child side ───────────────────────────────────────────────────────────────────────────────────────────────

async def _serve() -> None:
    from ingest_core.extract import extract_text
    from ingest_core.media import extract_media_file
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while True:
        line = await reader.readline()
        if not line:
            return
        req = json.loads(line)
        OCR_METADATA.set({})
        PDF_PAGES.set([])
        reply: dict = {}
        try:
            if req.get("media"):
                text = await extract_media_file(req["path"], req["fname"])
            else:
                with open(req["path"], "rb") as f:
                    data = f.read()
                text = await extract_text(data, req["fname"])
                del data
            with open(req["path"] + ".txt", "w", encoding="utf-8", errors="surrogatepass") as f:
                f.write(text or "")
            # page texts can be as large as the text itself: a side file, never the reply line
            with open(req["path"] + ".pages", "w", encoding="utf-8", errors="surrogatepass") as f:
                json.dump([list(p) for p in (PDF_PAGES.get() or [])], f)
            reply = {"ok": True, "chars": len(text or ""), "ocr_metadata": OCR_METADATA.get() or {}}
        except Exception as e:  # noqa: BLE001 - the parent decides what an extraction failure means
            reply = {"error": f"{type(e).__name__}: {e}"[:500]}
        reply["rss_kb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    _apply_limits()
    asyncio.run(_serve())
