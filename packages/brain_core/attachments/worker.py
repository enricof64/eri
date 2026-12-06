# SPDX-License-Identifier: AGPL-3.0-only
"""The sandbox entry point: `python -m brain_core.attachments.worker`.

Runs inside a throw-away container (no network, read-only root, non-root, no capabilities). Protocol:

    stdin : one JSON header line {"v":1,"name":"<client file name>"} then the raw attachment bytes
    stdout: exactly ONE JSON line in the fixed schema of `schema.py` (and nothing else, ever)
    stderr: not collected by the gate

It re-runs the policy on what it received (defence in depth: the gate and the sandbox use the same code) and
then the extractor. The sandbox can only ever answer through that one line, which the gate re-validates.
"""
from __future__ import annotations

import json
import signal
import sys

from . import extractors, policy, schema


def run_job(name: str, data: bytes, limits: policy.Limits) -> bytes:
    """Pure function used by the entry point and by in-process tests: bytes in, one JSON line out."""
    dec = policy.decide(name, data, limits)
    if isinstance(dec, policy.Reject):
        return schema.err_line(dec.reason)
    try:
        text, images, stats, truncated = extractors.extract(dec.kind, data, limits)
    except extractors.Refuse as e:
        return schema.err_line(e.reason)
    except (MemoryError, RecursionError):
        return schema.err_line("resource_limit")
    except Exception:  # noqa: BLE001 - hostile input: any surprise is a refusal, never a crash with a traceback
        return schema.err_line("extractor_error")
    line = schema.ok_line(dec.kind, text, images, truncated, stats)
    if len(line) > limits.max_output_bytes:
        return schema.err_line("output_too_large")
    return line


def _alarm(_sig, _frm):
    sys.stdout.buffer.write(schema.err_line("timeout"))
    sys.stdout.flush()
    raise SystemExit(0)


def main() -> int:
    limits = policy.Limits.from_env()
    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(30)
    inp = sys.stdin.buffer
    header = inp.readline(4096)
    try:
        name = json.loads(header).get("name", "")
    except (ValueError, AttributeError):
        sys.stdout.buffer.write(schema.err_line("bad_header"))
        return 0
    data = inp.read(limits.max_bytes + 1)
    if len(data) > limits.max_bytes:
        sys.stdout.buffer.write(schema.err_line(policy.R_TOO_LARGE))
        return 0
    sys.stdout.buffer.write(run_job(name if isinstance(name, str) else "", data, limits))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
