# SPDX-License-Identifier: AGPL-3.0-only
"""One run of ERI Chat's `python` tool, inside a network-less sandbox (SPEC §158).

Started by code-runner (`python3 -u -m eri_pyworker`, cwd /work on a tmpfs).
It imports the scientific stack FIRST, then prints `{"ready": true, ...}`:
a warm worker waiting in the pool has already paid for the imports. Then it
reads ONE job (a JSON line on stdin), runs it and prints ONE result line,
and exits — a worker never serves two jobs, so nothing leaks between runs.

Job:    {"code", "inputs": [{name, data}], "scratch": [{name, data}],
         "timeout_s", "max_output", "max_file_bytes", "max_files_bytes", "max_files"}
        (`data` base64; inputs land read-only in /work/inputs, scratch files
        — the conversation's earlier outputs — in /work)
Result: {"ok", "stdout", "stderr", "error", "files": [{name, size, data}],
         "exec_ms", "truncated"}

The protocol uses a private copy of the original stdout: fds 1 and 2 are
pointed at files, so what the code (or a subprocess) prints is captured and
can never corrupt the result line.
"""
from __future__ import annotations

import ast
import base64
import json
import os
import resource
import signal
import sys
import time
import traceback

WORK = os.environ.get("ERI_PY_WORK", "/work")
INPUTS = os.path.join(WORK, "inputs")
OUT_DIR = os.environ.get("ERI_PY_OUT", "/tmp/eri-py")
_FIG_PREFIX = "figure_"


def _preload() -> list:
    have = []
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot  # noqa: F401
        have.append("matplotlib")
    except Exception:  # noqa: BLE001 — not installed: fine
        pass
    for mod in ("numpy", "pandas", "dateutil", "numpy_financial", "ericalc"):
        try:
            __import__(mod)
            have.append(mod)
        except Exception:  # noqa: BLE001
            pass
    return have


def _safe_name(name: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/")).strip()
    base = "".join(c if c.isalnum() or c in "._- " else "_" for c in base).strip(". ")
    return base[:120] or "file"


def _write(dirpath: str, items: list, readonly: bool) -> list:
    os.makedirs(dirpath, exist_ok=True)
    names = []
    for it in items or []:
        name = _safe_name(it.get("name"))
        stem, ext = os.path.splitext(name)
        k = 1
        while name in names:
            k += 1
            name = f"{stem}_{k}{ext}"
        p = os.path.join(dirpath, name)
        with open(p, "wb") as f:
            f.write(base64.b64decode(it.get("data") or ""))
        if readonly:
            os.chmod(p, 0o444)
        names.append(name)
    if readonly:
        os.chmod(dirpath, 0o555)
    return names


def _snapshot() -> dict:
    out = {}
    for root, dirs, files in os.walk(WORK):
        if os.path.abspath(root) == os.path.abspath(INPUTS):
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"
                   and os.path.abspath(os.path.join(root, d)) != os.path.abspath(INPUTS)]
        for fn in files:
            if fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out[os.path.relpath(p, WORK)] = (st.st_mtime_ns, st.st_size)
    return out


def _save_open_figures() -> None:
    """Figures drawn but never saved are saved as figure_N.png (as a notebook shows them)."""
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return
    for i, num in enumerate(plt.get_fignums(), 1):
        try:
            plt.figure(num).savefig(os.path.join(WORK, f"{_FIG_PREFIX}{i}.png"), dpi=110,
                                    bbox_inches="tight")
        except Exception:  # noqa: BLE001
            pass
    plt.close("all")


class _Timeout(BaseException):
    pass


def _on_alarm(signum, frame):
    raise _Timeout()


def _run_code(code: str, timeout_s: float) -> str:
    """Executes `code` like a notebook cell (the value of a final expression is
    printed). Returns the error text, "" when it ran to the end."""
    ns = {"__name__": "__main__", "__builtins__": __builtins__}
    try:
        tree = ast.parse(code, filename="<python>", mode="exec")
    except SyntaxError:
        return traceback.format_exc(limit=0)
    last = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last = ast.Expression(tree.body.pop().value)
    signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, max(0.1, float(timeout_s)))
    try:
        exec(compile(tree, "<python>", "exec"), ns)
        if last is not None:
            v = eval(compile(last, "<python>", "eval"), ns)
            if v is not None:
                print(repr(v))
        return ""
    except _Timeout:
        return f"TimeoutError: the code ran for more than {timeout_s:g} s and was stopped"
    except MemoryError:
        return "MemoryError: the code ran out of memory"
    except SystemExit as e:
        return "" if e.code in (None, 0) else f"SystemExit: {e.code}"
    except BaseException:  # noqa: BLE001 — the model gets the traceback to fix its code
        et, ev, tb = sys.exc_info()
        # only the frames of the model's code (not this worker's)
        while tb is not None and tb.tb_frame.f_code.co_filename != "<python>":
            tb = tb.tb_next
        # the last frames only, no chained «During handling…» noise
        return "".join(traceback.format_exception(et, ev, tb, limit=-4, chain=False))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass


def _read_capped(path: str, cap: int) -> tuple:
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError:
        return "", False
    cut = len(data) > cap
    return data[:cap].decode("utf-8", "replace"), cut


def _collect(before: dict, job: dict) -> tuple:
    after = _snapshot()
    changed = sorted((p for p, v in after.items() if before.get(p) != v),
                     key=lambda p: after[p][0])
    max_files = int(job.get("max_files") or 10)
    per = int(job.get("max_file_bytes") or 5 * 1024 * 1024)
    total = int(job.get("max_files_bytes") or 8 * 1024 * 1024)
    files, skipped, used = [], [], 0
    for rel in changed:
        size = after[rel][1]
        if len(files) >= max_files or size > per or used + size > total:
            skipped.append({"name": rel, "size": size})
            continue
        with open(os.path.join(WORK, rel), "rb") as f:
            data = f.read()
        used += len(data)
        files.append({"name": rel, "size": len(data), "data": base64.b64encode(data).decode()})
    return files, skipped


def main() -> int:
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
    have = _preload()
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path, err_path = os.path.join(OUT_DIR, "stdout"), os.path.join(OUT_DIR, "stderr")
    proto.write(json.dumps({"ready": True, "have": have,
                            "python": "%d.%d.%d" % sys.version_info[:3]}) + "\n")
    proto.flush()
    line = sys.stdin.readline()
    t0 = time.perf_counter()
    if not line.strip():
        return 0
    job = json.loads(line)
    os.makedirs(WORK, exist_ok=True)
    os.chdir(WORK)
    _write(WORK, job.get("scratch") or [], readonly=False)
    if job.get("inputs"):
        _write(INPUTS, job["inputs"], readonly=True)
    before = _snapshot()
    timeout_s = float(job.get("timeout_s") or 30)
    # CPU seconds: a busy C loop that ignores the alarm is still stopped
    ru = resource.getrusage(resource.RUSAGE_SELF)
    cpu = int(ru.ru_utime + ru.ru_stime + timeout_s) + 2
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    fo = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    fe = os.open(err_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(fo, 1)
    os.dup2(fe, 2)
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", errors="replace", closefd=False,
                       buffering=1)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", errors="replace", closefd=False,
                       buffering=1)
    error = _run_code(str(job.get("code") or ""), timeout_s)
    try:
        _save_open_figures()
    except BaseException:  # noqa: BLE001
        pass
    sys.stdout.flush()
    sys.stderr.flush()
    exec_ms = round((time.perf_counter() - t0) * 1000, 1)
    cap = int(job.get("max_output") or 20000)
    out, cut_o = _read_capped(out_path, cap)
    err, cut_e = _read_capped(err_path, cap // 2)
    files, skipped = _collect(before, job)
    proto.write(json.dumps({"ok": not error, "stdout": out, "stderr": err, "error": error[-4000:],
                            "files": files, "skipped": skipped, "exec_ms": exec_ms,
                            "truncated": cut_o or cut_e}) + "\n")
    proto.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
