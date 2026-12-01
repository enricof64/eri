# SPDX-License-Identifier: AGPL-3.0-only
"""A tiny OpenAPI tool server for the tests (FastAPI, uvicorn on 127.0.0.1).

A fictional pantry: `GET /items` (query), `GET /items/{item_id}`,
`POST /items` (JSON object body -> merged arguments), `DELETE /items/{item_id}`,
`POST /tags` (JSON array body -> `body` argument), `GET /big`, `GET /fail`.
`/secure/...` is the same idea behind `Authorization: Bearer test-secret`
(its document too: `/secure/openapi.json`). `/twostep/...` is a download
queue with propose/confirm actions.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field


class _State:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.items = {"1": {"id": "1", "title": "Flour", "qty": 2}, "2": {"id": "2", "title": "Rice", "qty": 1}}


STATE = _State()

app = FastAPI(title="Fake Pantry", version="0.1.0",
              description="A fictional pantry used by the brain-assist tests.")


class ItemIn(BaseModel):
    title: str = Field(description="What it is")
    qty: int = Field(1, ge=1, description="How many")


@app.get("/items", operation_id="list_items", summary="List the pantry items")
def list_items(q: Optional[str] = None, limit: int = 10):
    STATE.calls.append({"op": "list_items", "args": {"q": q, "limit": limit}})
    out = [i for i in STATE.items.values() if not q or q.lower() in i["title"].lower()]
    return out[:limit]


@app.get("/items/{item_id}", operation_id="get_item", summary="One item",
         description="Returns one item by id.")
def get_item(item_id: str):
    STATE.calls.append({"op": "get_item", "args": {"item_id": item_id}})
    if item_id not in STATE.items:
        raise HTTPException(404, "no such item")
    return STATE.items[item_id]


@app.post("/items", operation_id="add_item", summary="Add an item")
def add_item(item: ItemIn):
    STATE.calls.append({"op": "add_item", "args": item.model_dump()})
    iid = str(len(STATE.items) + 1)
    STATE.items[iid] = {"id": iid, **item.model_dump()}
    return STATE.items[iid]


@app.delete("/items/{item_id}", operation_id="remove_item", summary="Remove an item")
def remove_item(item_id: str):
    STATE.calls.append({"op": "remove_item", "args": {"item_id": item_id}})
    return {"removed": STATE.items.pop(item_id, None) is not None}


@app.post("/tags", operation_id="set_tags", summary="Replace the tags")
def set_tags(tags: List[str]):
    STATE.calls.append({"op": "set_tags", "args": {"body": tags}})
    return {"tags": tags}


def _pl(items, **kw):
    return {"type": "progress_list", "title": "Books", "items": items, **kw}


@app.get("/show", operation_id="show", summary="Per-item result with a display (SPEC 312)")
def show(kind: str = "ok"):
    rows = [{"id": "a", "esito": "imported"}, {"id": "b", "esito": "downloading"}]
    disp: Any = {
        "ok": _pl([{"id": "a", "label": "Dune", "sublabel": "Herbert", "status": "done"},
                   {"id": "b", "label": "Emma", "status": "downloading", "progress": 0.4},
                   {"id": "c", "label": "Odd", "status": "weird"}], summary="1 of 3 done"),
        "html": _pl([{"id": "a", "label": "<img src=x onerror=1>Dune<script>x</script>", "status": "done"}]),
        "bad": {"type": "progress_list", "items": "nope"},
        "empty": _pl([]),
        "many": _pl([{"id": str(i), "label": "x" * 500, "status": "queued"} for i in range(150)]),
    }[kind]
    return {"results": rows, "display": disp}


@app.get("/showbig", operation_id="showbig", summary="A display inside a result bigger than the cap")
def showbig():
    return {"results": [{"id": str(i), "riepilogo": "r" * 80} for i in range(40)],
            "display": _pl([{"id": "a", "label": "Dune", "status": "done"}])}


@app.get("/big", operation_id="big", summary="A long answer", response_class=PlainTextResponse)
def big():
    return "x" * 20000


@app.get("/fail", operation_id="fail", summary="Always fails")
def fail():
    return JSONResponse({"detail": "backend down"}, status_code=500)


secure = FastAPI(title="Fake Secure Pantry", version="0.1.0")


@secure.middleware("http")
async def _auth(request: Request, call_next):
    if request.headers.get("authorization") != "Bearer test-secret":
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return await call_next(request)


@secure.get("/count", operation_id="count_items", summary="How many items")
def count_items():
    STATE.calls.append({"op": "count_items", "args": {}})
    return {"count": len(STATE.items)}


app.mount("/secure", secure)


# Two-step actions, like a media library's (2026-10-14): a POST that only
# proposes and returns a token, then the POST that does it.
twostep = FastAPI(title="Fake Queue", version="0.1.0")
_TOKENS: Dict[str, str] = {}


class QueueReq(BaseModel):
    item_id: str = Field(description="id of the queued download")


class TokenReq(BaseModel):
    token: str


@twostep.get("/queue", operation_id="queue_status", summary="What is downloading")
def queue_status():
    STATE.calls.append({"op": "queue_status", "args": {}})
    return [{"id": "7", "title": "Some Film", "state": "stalled"}]


@twostep.post("/queue/propose_removal", operation_id="proponi_rimozione",
              summary="PASSO 1 — mostra cosa verrebbe tolto dalla coda e restituisce un gettone")
def proponi_rimozione(req: QueueReq):
    STATE.calls.append({"op": "proponi_rimozione", "args": req.model_dump()})
    _TOKENS["tok-" + req.item_id] = req.item_id
    return {"to_confirm": req.item_id, "token": "tok-" + req.item_id, "expires_in_s": 600}


@twostep.post("/suspicious/remove", operation_id="remove_suspicious",
              summary="First step to remove a suspicious download: shows what would happen")
def remove_suspicious(req: QueueReq):
    STATE.calls.append({"op": "remove_suspicious", "args": req.model_dump()})
    return {"plan": "remove " + req.item_id, "token": "sus-" + req.item_id}


@twostep.post("/queue/confirm_removal", operation_id="conferma_rimozione",
              summary="PASSO 2 — toglie dalla coda il download proposto (serve il gettone del passo 1)")
def conferma_rimozione(req: TokenReq):
    STATE.calls.append({"op": "conferma_rimozione", "args": req.model_dump()})
    if _TOKENS.pop(req.token, None) is None:
        raise HTTPException(400, "unknown token")
    return {"ok": True}


@twostep.post("/queue/resume", operation_id="resume_download", summary="Resume a download")
def resume_download(req: QueueReq):
    STATE.calls.append({"op": "resume_download", "args": req.model_dump()})
    return {"resumed": req.item_id}


app.mount("/twostep", twostep)


def start() -> str:
    """Start the server in a thread; returns its base URL."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started:
        if time.time() - t0 > 10:
            raise RuntimeError("fake OpenAPI server did not start")
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"
