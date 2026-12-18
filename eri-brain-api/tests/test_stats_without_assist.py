# SPDX-License-Identifier: MPL-2.0
"""`/v1/stats` on a memory install (no brain-assist, no ASSIST_INTERNAL_TOKEN): the task count is skipped quietly,
without a traceback in the log (installer finding F2, 2026-12-18). Fictional data."""
import asyncio

from conftest import patch_server
from brain_api import overview as ov


class _Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, *a, **k): pass
    def fetchall(self): return []
    def fetchone(self): return (0, 0, None)


class _Conn:
    def cursor(self): return _Cur()
    def close(self): pass


def _compute(monkeypatch):
    monkeypatch.setattr(ov, "get_pg_conn", lambda: _Conn())

    async def chunks(scopes): return 0
    monkeypatch.setattr(ov, "_chunk_count", chunks, raising=False)
    return asyncio.new_event_loop().run_until_complete(ov._stats_compute("alice", ["alice"]))


def test_no_assist_token_means_no_task_lookup_and_no_traceback(monkeypatch, capsys):
    patch_server(monkeypatch, "_assist_internal_token", lambda: "")
    called = []

    async def boom(*a, **k):
        called.append(1)
    monkeypatch.setattr(ov, "_own_tasks", boom)
    d = _compute(monkeypatch)
    out = capsys.readouterr()
    assert d["tasks"] is None and not called
    assert "Traceback" not in out.out + out.err and "non leggibili" not in out.out + out.err


def test_an_assist_refusal_degrades_silently(monkeypatch, capsys):
    from fastapi import HTTPException
    patch_server(monkeypatch, "_assist_internal_token", lambda: "tok")

    async def refuse(*a, **k):
        raise HTTPException(503, "tasks: not configured")
    monkeypatch.setattr(ov, "_own_tasks", refuse)
    d = _compute(monkeypatch)
    out = capsys.readouterr()
    assert d["tasks"] is None and "Traceback" not in out.out + out.err
