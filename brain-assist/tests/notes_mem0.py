# SPDX-License-Identifier: MPL-2.0
"""A eri-brain-api's `/v1/internal/notes/*` for brain-assist's tests: the REAL router
and service of `eri-brain-api/notes_store.py` over `MemoryNoteStore`, behind a
service-credential check, reached through the test transport. Not a second
implementation: what the contract suite proves about the internal backend is
what eri-brain-api runs (only the storage layer differs, and that has its own tests
in eri-brain-api/tests/test_notes_store.py and tests/pg_notes_check.py).
"""
from __future__ import annotations

import os
import sys
from typing import Callable, Iterable, Optional

import httpx

_API = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "eri-brain-api")
if _API not in sys.path:
    sys.path.insert(1, _API)

import notes_store  # noqa: E402


class Mem0Notes:
    def __init__(self, clock: Optional[Callable[[], int]] = None, personal: Iterable[str] = ("alice", "bob"),
                 token: str = "svc"):
        from fastapi import FastAPI, Header, HTTPException
        from fastapi.testclient import TestClient

        self.store = notes_store.MemoryNoteStore()
        self.service = notes_store.NoteService(self.store, clock)
        self.personal = set(personal)
        self.requests: list = []

        def require_service(authorization: str = Header("")):
            if authorization != f"Bearer {token}":
                raise HTTPException(403, "service credential only")

        app = FastAPI()
        app.include_router(notes_store.make_router(get_service=lambda: self.service,
                                                   require_service=require_service,
                                                   is_personal=lambda u: u in self.personal))
        self.client = TestClient(app)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append((req.method, req.url.path, dict(req.url.params)))
        headers = {k: v for k, v in req.headers.items() if k.lower() in ("authorization", "content-type")}
        r = self.client.request(req.method, req.url.raw_path.decode(), content=req.content, headers=headers)
        out = {"content-type": r.headers["content-type"]} if "content-type" in r.headers else {}
        return httpx.Response(r.status_code, content=r.content, headers=out)

    @staticmethod
    def owns(req: httpx.Request) -> bool:
        return req.url.host == "mem0" and req.url.path.startswith("/v1/internal/notes")
