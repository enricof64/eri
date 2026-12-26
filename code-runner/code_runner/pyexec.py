# SPDX-License-Identifier: MPL-2.0
"""ERI Chat's `python` tool: short Python runs with NO network (SPEC §158).

brain-assist never runs code; it sends the code (and the files the model
named) to `POST /python/run` and gets stdout and the files written back.
Everything else is ERI Code's sandbox, reused:

- the image is CODE_SANDBOX_IMAGE (Python 3.14), started through
  code-docker-proxy with the session label and the same hardening as a
  session (`--user`, `--cap-drop ALL`, `no-new-privileges`, read-only root,
  memory = swap, CPUs, pids) but `--network none`, smaller limits
  (CODE_PYTHON_MEM/CPUS/PIDS) and /work on a tmpfs: nothing on the host
  is writable from inside;
- the packages come from the shared toolchains (SPEC §135): once per
  toolchain generation a throwaway, network-less container installs
  CODE_PYTHON_PACKAGES with `pip --no-index` from `python/wheels` into
  `<state>/python/env/<key>/site` (only what the cache holds; nothing is
  downloaded), with the helper module `ericalc` and the worker beside it in
  `lib/`. Every run mounts that directory READ-ONLY at /opt/eri-py;
- warm pool: CODE_PYTHON_POOL workers are started ahead, each with numpy and
  pandas already imported, waiting for ONE job on stdin. A worker serves one
  job and exits (no state crosses runs, conversations or people); the pool
  refills behind it. An empty pool starts one cold;
- per-conversation scratch: the files a run writes are kept in
  `<state>/python/scratch/<hash of the scope>/` for CODE_PYTHON_SCRATCH_DAYS
  and copied back into /work at the next run of the same conversation.
  The model's input files go to /work/inputs read-only.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import sandbox, toolchains
from .config import Settings, settings

log = logging.getLogger("code_runner.pyexec")

LABEL_PREFIX = "py-"            # value of sandbox.LABEL on these containers
NAME_PREFIX = "eri-py-"
MOUNT = "/opt/eri-py"
WORK = "/work"
FILES_DIR = os.path.join(os.path.dirname(__file__), "pyfiles")
LIB_FILES = ("eri_pyworker.py", "ericalc.py", "eri_bridge.py")   # eri_bridge: Code Mode (pybridge.py)
ENV_KEEP = 2                    # env directories kept (the current one + one before)

MAX_CODE_CHARS = 100_000
MAX_INPUTS = 10
MAX_INPUT_BYTES = 20 * 1024 * 1024        # all inputs of one run, decoded
MAX_FILE_BYTES = 5 * 1024 * 1024          # one returned file
MAX_FILES_BYTES = 8 * 1024 * 1024         # all returned files of one run
MAX_FILES = 10
MAX_SCRATCH_BYTES = 20 * 1024 * 1024      # a conversation's scratch, sent back in
MAX_OUTPUT = 20_000                       # stdout characters (stderr: half)


class PyError(Exception):
    def __init__(self, code: str, msg: str, status: int = 503):
        super().__init__(msg)
        self.code = code
        self.status = status


# ── the package environment ─────────────────────────────────────────────────

def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def wheel_names(s: Settings) -> List[str]:
    """Distribution names (normalised) of the wheels in the shared cache."""
    d = os.path.join(toolchains.runner_dir(s), "current", "python", "wheels")
    try:
        files = os.listdir(d)
    except OSError:
        return []
    return sorted({_norm(f.split("-", 1)[0]) for f in files if f.endswith(".whl")})


def wanted(s: Settings, have: List[str]) -> List[str]:
    """CODE_PYTHON_PACKAGES that the cache holds (the rest is not installed)."""
    hs = set(have)
    return [p for p in s.py_packages if _norm(p) in hs]


def _lib_hash() -> str:
    h = hashlib.sha256()
    for fn in LIB_FILES:
        with open(os.path.join(FILES_DIR, fn), "rb") as f:
            h.update(fn.encode() + b"\0" + f.read())
    return h.hexdigest()


def env_key(s: Settings, generation: str, pkgs: List[str]) -> str:
    raw = json.dumps([s.sandbox_image, generation, sorted(pkgs), _lib_hash()])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def env_root(s: Settings) -> str:
    return os.path.join(s.state_dir, "python", "env")


def scratch_root(s: Settings) -> str:
    return os.path.join(s.state_dir, "python", "scratch")


def build_argv(s: Settings, name: str, out_host_dir: str, pkgs: List[str]) -> List[str]:
    """A throwaway, network-less container that installs `pkgs` from the
    shared wheels into /out/site (offline: `--no-index`) and byte-compiles
    /out/lib. The toolchains are mounted read-only, as in a session."""
    argv = sandbox.base_args(s, name, LABEL_PREFIX + "build", "none")
    argv += ["-v", f"{s.toolchains_dir.rstrip('/')}:{toolchains.MOUNT}:ro"] if pkgs else []
    argv += ["-v", f"{out_host_dir}:/out:rw", s.sandbox_image]
    cmds = []
    if pkgs:
        cmds.append("python3 -m pip install --no-index --no-cache-dir --disable-pip-version-check "
                    "--no-warn-script-location --quiet --find-links "
                    f"{toolchains.CURRENT}/python/wheels --target /out/site " + " ".join(pkgs))
    cmds.append("python3 -m compileall -q /out/lib")
    return argv + ["sh", "-c", " && ".join(cmds)]


def worker_argv(s: Settings, name: str, env_host_dir: str) -> List[str]:
    """`docker run -i` of one worker: no network, the env read-only, /work and
    /tmp on tmpfs (owned by the file uid), small limits."""
    uid, gid = s.file_uid, s.file_gid
    return [s.docker_bin, "run", "-i", "--rm", "--name", name,
            "--label", f"{sandbox.LABEL}={LABEL_PREFIX}pool",
            "--user", f"{uid}:{gid}",
            "--memory", s.py_mem, "--memory-swap", s.py_mem, "--cpus", str(s.py_cpus),
            "--pids-limit", str(s.py_pids),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
            "--tmpfs", f"{WORK}:rw,nosuid,nodev,size=512m,uid={uid},gid={gid},mode=0700",
            "--tmpfs", f"{sandbox.HOME}:rw,nosuid,nodev,size=64m,uid={uid},gid={gid},mode=0700",
            "--network", "none",
            "-e", f"HOME={sandbox.HOME}", "-e", "LANG=C.UTF-8", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", f"PYTHONPATH={MOUNT}/lib:{MOUNT}/site", "-e", "MPLBACKEND=Agg",
            "-e", "MPLCONFIGDIR=/tmp/mpl", "-e", f"OMP_NUM_THREADS={s.py_cpus}",
            "-e", f"OPENBLAS_NUM_THREADS={s.py_cpus}", "-e", f"ERI_PY_WORK={WORK}",
            "-v", f"{env_host_dir}:{MOUNT}:ro", "-w", WORK, s.sandbox_image,
            "python3", "-u", "-m", "eri_pyworker"]


def _chown_tree(path: str, s: Settings) -> None:
    if os.geteuid() != 0:
        return
    for dirpath, dirnames, filenames in os.walk(path):
        for p in [dirpath] + [os.path.join(dirpath, x) for x in dirnames + filenames]:
            try:
                os.lchown(p, s.file_uid, s.file_gid)
            except OSError:
                pass


@dataclass
class Env:
    key: str
    path: str                      # runner side
    packages: List[str] = field(default_factory=list)   # installed distributions
    generation: str = ""


def _installed(site: str) -> List[str]:
    try:
        names = os.listdir(site)
    except OSError:
        return []
    return sorted({_norm(n[:-len(".dist-info")].rsplit("-", 1)[0]) for n in names
                   if n.endswith(".dist-info")})


def _gc_envs(root: str, keep: str) -> None:
    try:
        rows = [(os.path.getmtime(os.path.join(root, n)), n) for n in os.listdir(root)]
    except OSError:
        return
    done = sorted((r for r in rows if "." not in r[1]), reverse=True)
    old = {n for _, n in done[ENV_KEEP:]} | {n for _, n in rows if ".tmp-" in n}
    for n in old - {keep}:
        shutil.rmtree(os.path.join(root, n), ignore_errors=True)


# ── the pool ────────────────────────────────────────────────────────────────

@dataclass
class Worker:
    name: str
    pipe: sandbox.Pipe
    key: str
    started: float
    ready_ms: float = 0.0
    info: Dict[str, Any] = field(default_factory=dict)

    def alive(self) -> bool:
        p = self.pipe.proc
        return p is not None and p.returncode is None


class PyPool:
    def __init__(self, s: Optional[Settings] = None):
        self._s = s
        self.env: Optional[Env] = None
        self.spare: List[Worker] = []
        self.running: Dict[str, Worker] = {}
        self._env_lock = asyncio.Lock()
        self._sem: Optional[asyncio.Semaphore] = None
        self._refilling = False
        self.stats: Dict[str, Any] = {"runs": 0, "warm": 0, "cold": 0, "errors": 0,
                                      "last_ms": None, "build_s": None, "build_error": ""}

    @property
    def s(self) -> Settings:
        return self._s or settings()

    def owns(self, name: str) -> bool:
        from . import pybridge          # Code Mode programs (their own containers) are live runs too
        return name in self.running or any(w.name == name for w in self.spare) \
            or name.startswith(NAME_PREFIX + "build-") or any(r.name == name for r in pybridge.RUNS.values())

    # environment
    async def ensure_env(self) -> Env:
        s = self.s
        view = toolchains.view(s)
        have = wheel_names(s) if view is not None and view.wheels else []
        pkgs = wanted(s, have)
        gen = view.generation if view is not None else ""
        key = env_key(s, gen, pkgs)
        if self.env is not None and self.env.key == key:
            return self.env
        async with self._env_lock:
            if self.env is not None and self.env.key == key:
                return self.env
            path = os.path.join(env_root(s), key)
            if not os.path.isfile(os.path.join(path, ".ok")):
                await self._build(s, path, pkgs)
            env = Env(key=key, path=path, packages=_installed(os.path.join(path, "site")),
                      generation=gen)
            self.env = env
            await asyncio.to_thread(_gc_envs, env_root(s), key)
            # workers of an older environment are not used any more
            old = [w for w in self.spare if w.key != key]
            self.spare = [w for w in self.spare if w.key == key]
            for w in old:
                asyncio.get_running_loop().create_task(w.pipe.stop(s))
            return env

    async def _build(self, s: Settings, path: str, pkgs: List[str]) -> None:
        t0 = time.time()
        tmp = f"{path}.tmp-{uuid.uuid4().hex[:6]}"
        os.makedirs(os.path.join(tmp, "site"))
        os.makedirs(os.path.join(tmp, "lib"))
        for fn in LIB_FILES:
            shutil.copy2(os.path.join(FILES_DIR, fn), os.path.join(tmp, "lib", fn))
        _chown_tree(tmp, s)
        host = s.host_path(tmp)
        name = f"{NAME_PREFIX}build-{os.path.basename(path)[:8]}"
        r = await sandbox.exec_cmd(build_argv(s, name, host, pkgs), timeout=900)
        if r["rc"] != 0 and pkgs:
            # one at a time: a package whose dependencies the cache lacks is left out
            log.warning("python env: install of %s failed (%s); trying one by one",
                        pkgs, (r["err"] or r["out"])[-300:])
            for p in pkgs:
                r1 = await sandbox.exec_cmd(build_argv(s, name, host, [p]), timeout=900)
                if r1["rc"] != 0:
                    log.warning("python env: %s not installed: %s", p, (r1["err"] or r1["out"])[-200:])
            r = await sandbox.exec_cmd(build_argv(s, name, host, []), timeout=300)
        if r["rc"] != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            self.stats["build_error"] = (r["err"] or r["out"])[-300:]
            raise PyError("python.env_failed", "the Python environment could not be prepared")
        with open(os.path.join(tmp, "env.json"), "w", encoding="utf-8") as f:
            json.dump({"packages": _installed(os.path.join(tmp, "site")), "requested": pkgs,
                       "built": round(time.time())}, f)
        open(os.path.join(tmp, ".ok"), "w").close()
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        os.rename(tmp, path)
        self.stats["build_s"] = round(time.time() - t0, 1)
        self.stats["build_error"] = ""
        log.info("python env %s ready in %.1fs: %s", os.path.basename(path), time.time() - t0,
                 ", ".join(_installed(os.path.join(path, "site"))) or "standard library only")

    # workers
    async def _spawn(self, env: Env) -> Worker:
        s = self.s
        name = f"{NAME_PREFIX}{uuid.uuid4().hex[:12]}"
        t0 = time.perf_counter()
        pipe = sandbox.Pipe(worker_argv(s, name, s.host_path(env.path)), name)
        await pipe.start()
        w = Worker(name=name, pipe=pipe, key=env.key, started=time.time())
        try:
            line = await asyncio.wait_for(pipe.readline(), 90)
        except asyncio.TimeoutError:
            line = None
        if not line:
            await pipe.stop(s)
            raise PyError("python.start_failed", "the Python sandbox did not start: "
                          + (pipe.stderr_tail.strip()[-300:] or "no output"))
        try:
            w.info = json.loads(line)
        except ValueError:
            w.info = {}
        w.ready_ms = round((time.perf_counter() - t0) * 1000, 1)
        return w

    def refill(self) -> None:
        if self._refilling or self.s.py_pool <= 0:
            return
        self._refilling = True
        asyncio.get_running_loop().create_task(self._refill())

    async def _refill(self) -> None:
        try:
            env = await self.ensure_env()
            self.spare = [w for w in self.spare if w.alive()]
            while len(self.spare) < self.s.py_pool:
                self.spare.append(await self._spawn(env))
        except Exception as e:  # noqa: BLE001 — the next run starts cold
            log.warning("python pool refill: %s", e)
        finally:
            self._refilling = False

    async def _take(self, env: Env) -> Tuple[Worker, bool]:
        while self.spare:
            w = self.spare.pop(0)
            if w.key == env.key and w.alive():
                return w, True
            asyncio.get_running_loop().create_task(w.pipe.stop(self.s))
        return await self._spawn(env), False

    async def run(self, job: Dict[str, Any], scope: str = "") -> Dict[str, Any]:
        s = self.s
        if not s.py_enabled:
            raise PyError("python.disabled", "the python tool is turned off (CODE_PYTHON=0)")
        t0 = time.perf_counter()
        env = await self.ensure_env()
        if self._sem is None:
            self._sem = asyncio.Semaphore(s.py_concurrency)
        timeout_s = min(float(job.get("timeout_s") or s.py_timeout_s), s.py_max_timeout_s)
        sdir = scratch_dir(s, scope) if scope else ""
        scratch = await asyncio.to_thread(load_scratch, sdir) if sdir else []
        payload = {"code": job.get("code") or "", "inputs": job.get("inputs") or [],
                   "scratch": scratch, "timeout_s": timeout_s, "max_output": MAX_OUTPUT,
                   "max_file_bytes": MAX_FILE_BYTES, "max_files_bytes": MAX_FILES_BYTES,
                   "max_files": MAX_FILES}
        try:
            await asyncio.wait_for(self._sem.acquire(), 60)
        except asyncio.TimeoutError:
            raise PyError("python.busy", "too many Python runs at once: try again in a moment", 429)
        w: Optional[Worker] = None
        try:
            t_start = time.perf_counter()
            w, warm = await self._take(env)
            start_ms = round((time.perf_counter() - t_start) * 1000, 1)
            self.running[w.name] = w
            self.refill()
            await w.pipe.send(payload)
            try:
                line = await asyncio.wait_for(w.pipe.readline(), timeout_s + 15)
                timed_out = False
            except asyncio.TimeoutError:
                line, timed_out = None, True
            res = parse_result(line, timed_out, timeout_s, s.py_mem, w.pipe.stderr_tail)
            for k, v in (("stdout", ""), ("stderr", ""), ("error", ""), ("files", []), ("skipped", [])):
                res.setdefault(k, v)
        finally:
            self._sem.release()
            if w is not None:
                self.running.pop(w.name, None)
                asyncio.get_running_loop().create_task(w.pipe.stop(s))
        files = res.get("files") or []
        if sdir and files:
            await asyncio.to_thread(save_scratch, s, sdir, files)
        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        self.stats["runs"] += 1
        self.stats["warm" if warm else "cold"] += 1
        self.stats["last_ms"] = total_ms
        if not res.get("ok"):
            self.stats["errors"] += 1
        res["timing"] = {"total_ms": total_ms, "start_ms": start_ms, "exec_ms": res.get("exec_ms"),
                         "warm": warm, "worker_ready_ms": w.ready_ms if w else None}
        res["packages"] = env.packages
        res.pop("exec_ms", None)
        return res

    def status(self) -> Dict[str, Any]:
        s = self.s
        return {"enabled": s.py_enabled, "env": self.env.key if self.env else None,
                "packages": self.env.packages if self.env else [],
                "generation": self.env.generation if self.env else "",
                "spare": len([w for w in self.spare if w.alive()]), "pool": s.py_pool,
                "running": len(self.running), "limits": {"mem": s.py_mem, "cpus": s.py_cpus,
                                                         "timeout_s": s.py_timeout_s,
                                                         "max_timeout_s": s.py_max_timeout_s},
                **self.stats}

    async def shutdown(self) -> None:
        for w in self.spare:
            await w.pipe.stop(self.s)
        self.spare = []


def parse_result(line: Optional[bytes], timed_out: bool, timeout_s: float, mem: str,
                 stderr_tail: str = "") -> Dict[str, Any]:
    """The worker's result line, or why there is none (no answer in time; the
    container gone: the memory limit, or the CPU limit of a busy C loop)."""
    if timed_out:
        return {"ok": False, "error": f"TimeoutError: no result after {timeout_s:g} s (stopped)"}
    if not line:
        tail = (stderr_tail or "").strip()[-300:]
        return {"ok": False, "error": f"the sandbox was stopped before answering: memory limit ({mem}) "
                "or time limit reached" + (f" ({tail})" if tail else "")}
    try:
        res = json.loads(line)
    except ValueError:
        return {"ok": False, "error": "the sandbox answered something unreadable"}
    return res if isinstance(res, dict) else {"ok": False, "error": "unexpected sandbox answer"}


# ── per-conversation scratch ────────────────────────────────────────────────

def scratch_dir(s: Settings, scope: str) -> str:
    return os.path.join(scratch_root(s), hashlib.sha256(scope.encode()).hexdigest()[:24])


_SEG_BAD = re.compile(r"[^A-Za-z0-9._ -]")
V2 = "v2~"          # `~` is never in a legacy name (it is not in the allowed set): the prefix tells the formats apart
SEP = "%2F"         # same for `%`


def _segments(rel: str) -> List[str]:
    return [_SEG_BAD.sub("_", x) for x in rel.split("/") if x not in ("", ".", "..")]


def _scratch_name(rel: str) -> str:
    """On-disk name of a scratch file: `v2~` + the path segments joined by `%2F`. Reversible (a segment
    never holds `%` or `/`), so `report__2026.csv` stays itself and `a__..__b` cannot become a path."""
    return (V2 + SEP.join(_segments(rel)))[:200] if _segments(rel) else V2 + "file"


def _legacy_name(rel: str) -> str:
    """The name the previous format gave `rel` (segments joined by `__`): lets a rewrite replace its twin."""
    return "__".join(_segments(rel))[:200] or "file"


def _decode_name(n: str) -> str:
    """The path inside the working directory for an on-disk scratch name. Legacy names (no `v2~`) used `__`
    as the separator, so a legacy file with `__` in its own name still reads as a path: nothing in that
    format tells them apart, and the files expire with the scratch (CODE_PYTHON_SCRATCH_DAYS). Either way
    a segment is never `.`, `..` or empty."""
    raw = n[len(V2):].split(SEP) if n.startswith(V2) else n.split("__")
    parts = [x for x in raw if x not in ("", ".", "..")]
    return "/".join(parts) or "file"


def load_scratch(sdir: str) -> List[Dict[str, str]]:
    """The conversation's earlier outputs (newest first, up to MAX_SCRATCH_BYTES)."""
    try:
        names = os.listdir(sdir)
    except OSError:
        return []
    rows = []
    for n in names:
        p = os.path.join(sdir, n)
        if os.path.isfile(p) and not os.path.islink(p):
            rows.append((os.path.getmtime(p), n, os.path.getsize(p)))
    out, used, seen = [], 0, set()
    for _, n, size in sorted(rows, reverse=True):
        name = _decode_name(n)
        if name in seen:                       # the newest file of a path wins (legacy twin of a rewrite)
            continue
        if used + size > MAX_SCRATCH_BYTES:
            continue
        with open(os.path.join(sdir, n), "rb") as f:
            data = f.read()
        used += len(data)
        seen.add(name)
        out.append({"name": name, "data": base64.b64encode(data).decode()})
    return out


def save_scratch(s: Settings, sdir: str, files: List[Dict[str, Any]]) -> None:
    os.makedirs(sdir, exist_ok=True)
    for f in files:
        try:
            data = base64.b64decode(f.get("data") or "")
        except ValueError:
            continue
        rel = str(f.get("name") or "")
        with open(os.path.join(sdir, _scratch_name(rel)), "wb") as fh:
            fh.write(data)
        legacy = os.path.join(sdir, _legacy_name(rel))
        if os.path.isfile(legacy) and not os.path.islink(legacy):
            try:
                os.unlink(legacy)              # migrated: one copy, in the new format
            except OSError:
                pass
    gc_scratch(s)


def gc_scratch(s: Settings, now: Optional[float] = None) -> int:
    """Scratch dirs untouched for CODE_PYTHON_SCRATCH_DAYS are removed."""
    root = scratch_root(s)
    cutoff = (now or time.time()) - s.py_scratch_days * 86400
    n = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for d in names:
        p = os.path.join(root, d)
        try:
            if os.path.getmtime(p) < cutoff:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
        except OSError:
            pass
    return n


# ── request validation ──────────────────────────────────────────────────────

def clean_job(body: Dict[str, Any]) -> Dict[str, Any]:
    """Checks a /python/run body; raises PyError(422)."""
    code = body.get("code")
    if not isinstance(code, str) or not code.strip():
        raise PyError("python.no_code", "code is required", 422)
    if len(code) > MAX_CODE_CHARS:
        raise PyError("python.code_too_long", f"code over {MAX_CODE_CHARS} characters", 422)
    inputs = body.get("inputs") or []
    if not isinstance(inputs, list) or len(inputs) > MAX_INPUTS:
        raise PyError("python.inputs", f"at most {MAX_INPUTS} input files", 422)
    total = 0
    clean = []
    for it in inputs:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str) \
                or not isinstance(it.get("data"), str):
            raise PyError("python.inputs", "each input needs a name and base64 data", 422)
        try:
            n = len(base64.b64decode(it["data"], validate=True))
        except ValueError:
            raise PyError("python.inputs", f"input {it['name']!r} is not valid base64", 422) from None
        total += n
        clean.append({"name": it["name"][:200], "data": it["data"]})
    if total > MAX_INPUT_BYTES:
        raise PyError("python.inputs", f"inputs over {MAX_INPUT_BYTES // (1024 * 1024)} MB", 413)
    t = body.get("timeout_s")
    if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0):
        raise PyError("python.timeout", "timeout_s must be a positive number", 422)
    return {"code": code, "inputs": clean, "timeout_s": t}


POOL: Optional[PyPool] = None


def pool() -> PyPool:
    global POOL
    if POOL is None:
        POOL = PyPool()
    return POOL
