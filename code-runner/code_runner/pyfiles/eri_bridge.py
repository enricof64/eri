# SPDX-License-Identifier: MPL-2.0
"""One `run_code` program (Code Mode pilot, brain-assist SPEC §996), inside a network-less sandbox.

Started by code-runner (`python3 -u -m eri_bridge`, cold, small memory, nothing preloaded). Protocol, JSON lines:

    worker -> runner   {"ready": true}
    runner -> worker   {"code", "prelude", "tools": [names], "timeout_s", "max_calls", "max_output"}
    worker -> runner   {"call": {"tool", "args"}}          one per bridged tool call; then the worker WAITS
    runner -> worker   {"ok": bool, "text": str}           the answer (ok false = the call failed: RuntimeError)
                       {"abort": true}                      stop the program now
    worker -> runner   {"done": true, "ok", "stdout", "error", "calls"}      once, at the end

The program runs after `prelude` (the generated typed functions, each a single `_call(name, kwargs)`). The worker
has no secret and no network: a bridged call is a line on a private copy of stdout; what is allowed to happen
with it is decided on the other side (brain-assist), never here. The caps below (calls, time, output) are a
second line, not the first. The program's own fds 0, 1 and 2 are /dev/null and files: what it prints is
captured and can never forge a protocol line by printing.
"""
from __future__ import annotations

import json
import os
import resource
import signal
import sys
import time
import traceback

OUT_DIR = os.environ.get("ERI_PY_OUT", "/tmp/eri-bridge")


class _Timeout(BaseException):
    pass


class _Abort(BaseException):
    pass


def _on_alarm(signum, frame):
    raise _Timeout()


def _read_capped(path: str, cap: int) -> str:
    try:
        with open(path, "rb") as f:
            return f.read(cap + 1)[:cap].decode("utf-8", "replace")
    except OSError:
        return ""


def main() -> int:
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")      # private copies, above the program's reach
    rin = os.fdopen(os.dup(0), "r", encoding="utf-8")
    proto.write(json.dumps({"ready": True, "python": "%d.%d.%d" % sys.version_info[:3]}) + "\n")
    proto.flush()
    line = rin.readline()
    if not line.strip():
        return 0
    job = json.loads(line)
    tools = set(str(t) for t in job.get("tools") or [])
    max_calls = max(1, min(50, int(job.get("max_calls") or 50)))
    timeout_s = max(0.1, min(30.0, float(job.get("timeout_s") or 30)))
    cap = int(job.get("max_output") or 20000)
    calls = [0]

    def _call(name, kwargs):
        if name not in tools:
            raise RuntimeError(f"{name}: not available in run_code")
        calls[0] += 1
        if calls[0] > max_calls:
            raise RuntimeError(f"more than {max_calls} tool calls in one program")
        args = {k: v for k, v in dict(kwargs or {}).items() if v is not None}
        proto.write(json.dumps({"call": {"tool": name, "args": args}}, ensure_ascii=False) + "\n")
        proto.flush()
        reply = rin.readline()
        if not reply:
            raise _Abort()
        r = json.loads(reply)
        if r.get("abort"):
            raise _Abort()
        if not r.get("ok"):
            raise RuntimeError(str(r.get("text") or "tool call failed")[:1000])
        return str(r.get("text") or "")

    # CPU seconds: a busy loop that ignores the alarm is still stopped
    cpu = int(timeout_s) + 3
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path, err_path = os.path.join(OUT_DIR, "stdout"), os.path.join(OUT_DIR, "stderr")
    fo = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    fe = os.open(err_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    fn = os.open(os.devnull, os.O_RDONLY)
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(fo, 1)
    os.dup2(fe, 2)
    os.dup2(fn, 0)
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", errors="replace", closefd=False, buffering=1)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", errors="replace", closefd=False, buffering=1)
    sys.stdin = os.fdopen(0, "r", closefd=False)

    ns = {"__name__": "__main__", "_call": _call}
    error = ""
    t0 = time.perf_counter()
    signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        exec(compile(str(job.get("prelude") or ""), "<tools>", "exec"), ns)
        exec(compile(str(job.get("code") or ""), "<program>", "exec"), ns)
    except _Timeout:
        error = f"TimeoutError: the program ran for more than {timeout_s:g} s and was stopped"
    except _Abort:
        error = "the program was stopped"
    except MemoryError:
        error = "MemoryError: the program ran out of memory"
    except SystemExit as e:
        error = "" if e.code in (None, 0) else f"SystemExit: {e.code}"
    except BaseException:  # noqa: BLE001 — the model gets the traceback of ITS lines to fix its code
        et, ev, tb = sys.exc_info()
        while tb is not None and tb.tb_frame.f_code.co_filename != "<program>":
            tb = tb.tb_next
        error = "".join(traceback.format_exception(et, ev, tb, limit=-4, chain=False))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    out = _read_capped(out_path, cap)
    err = _read_capped(err_path, cap // 4)
    if err.strip() and not error:
        out = out + ("\n" if out and not out.endswith("\n") else "") + "[stderr]\n" + err
    proto.write(json.dumps({"done": True, "ok": not error, "stdout": out, "error": error[-4000:],
                            "calls": calls[0], "exec_ms": round((time.perf_counter() - t0) * 1000, 1)}) + "\n")
    proto.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
