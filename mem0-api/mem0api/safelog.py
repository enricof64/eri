# SPDX-License-Identifier: AGPL-3.0-only
"""Tracebacks for the log without the message (audit P-8).

`traceback.format_exc()` ends with the exception's own text, and a database or HTTP error repeats the values it
choked on (`DETAIL: Key (...)=(...)`, a request body). On this server those are a person's facts, so the log keeps
where it failed and the exception class, never the message."""
import sys
import traceback


def safe_trace() -> str:
    et, _ev, tb = sys.exc_info()
    if et is None:
        return "(no exception)"
    frames = "".join(f"  {f.filename}:{f.lineno} in {f.name}\n" for f in traceback.extract_tb(tb))
    return f"Traceback (frames only, message withheld):\n{frames}{et.__name__}"
