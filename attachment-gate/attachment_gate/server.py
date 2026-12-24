# SPDX-License-Identifier: MPL-2.0
"""attachment-gate: the only service that touches an inbound attachment before the agent sees an extract.

    POST /v1/scan   body = the raw bytes (application/octet-stream); headers X-Attach-Owner, X-Attach-Name,
                    X-Attach-Sender, X-Attach-Channel (mail|whatsapp|share), X-Attach-Trust (unknown|trusted),
                    X-Attach-Media-Kind, X-Attach-Mime (percent-encoded: they never appear in a URL, so never in an access log)
    GET  /v1/history?limit=50   header X-Attach-Owner
    GET  /health

brain-assist calls it with a bearer token over the internal network. The gate holds the quarantine, the audit log,
the antivirus client and the (restricted) Docker endpoint that launches the one-shot sandbox; brain-assist holds
none of them. Design and limits: docs/design/2026-12-06-mail-attachment-sandbox.md.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from brain_core.attachments import body, channels
from brain_core.attachments.body import Spool
from brain_core.attachments.clamd import Clamd
from brain_core.attachments.pipeline import Pipeline
from brain_core.attachments.policy import Limits
from brain_core.attachments.sandbox import DockerSandbox
from brain_core.attachments.store import Store

log = logging.getLogger("attachment_gate")
# the slowest upload the gate waits for, bytes/s: `ATTACH_UPLOAD_TIMEOUT_S` is the base, this adds time per byte announced
UPLOAD_RATE = 4 * 1024 * 1024


def _secret(name: str) -> str:
    path = os.getenv(f"{name}_FILE", "").strip()
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.getenv(name, "").strip()


async def _receive(request: Request, spool: Spool, cap: int) -> None:
    """Copy the request body into `spool`, stopping one byte past `cap` (the pipeline then records `too_large`)."""
    async for chunk in request.stream():
        if not chunk:
            continue
        chunk = chunk[:cap + 1 - spool.size]
        await run_in_threadpool(spool.write, chunk)
        if spool.size > cap:
            break


def build_pipeline(env: Optional[Dict[str, str]] = None) -> Pipeline:
    e = os.environ if env is None else env
    limits = Limits.from_env(e)
    store = Store(e.get("ATTACH_STATE_DIR", "/state"),
                  original_days=int(e.get("ATTACH_RETENTION_DAYS", "14") or 14),
                  audit_days=int(e.get("ATTACH_AUDIT_RETENTION_DAYS", "90") or 90))
    av = Clamd(e.get("CLAMD_ADDRESS", "tcp://attachment-clamav:3310"),
               timeout=float(e.get("ATTACH_AV_TIMEOUT_S", "60") or 60),
               total_timeout=float(e.get("ATTACH_AV_TOTAL_TIMEOUT_S", "300") or 300),
               rate=int(float(e.get("ATTACH_AV_MIN_MB_S", "2") or 2) * 1024 * 1024))
    image = e.get("ATTACH_SANDBOX_IMAGE", "").strip()
    if not image:
        raise RuntimeError("ATTACH_SANDBOX_IMAGE is required (the gate never parses attachments itself)")
    runner = DockerSandbox(image=image, limits=limits, memory=e.get("ATTACH_SANDBOX_MEMORY", "512m"),
                           timeout_s=float(e.get("ATTACH_SANDBOX_TIMEOUT_S", "40") or 40))
    return Pipeline(store, av, runner, limits, trusted_mode=channels.trusted_mode(e))


def create_app(pipeline: Optional[Pipeline] = None, token: Optional[str] = None) -> FastAPI:
    token = _secret("ATTACH_GATE_TOKEN") if token is None else token
    if not token:
        raise RuntimeError("ATTACH_GATE_TOKEN (or _FILE) is required: the gate does not run unauthenticated")
    pl = pipeline or build_pipeline()
    slots = threading.BoundedSemaphore(int(os.getenv("ATTACH_MAX_PARALLEL", "2") or 2))
    app = FastAPI(title="attachment-gate", docs_url=None, redoc_url=None, openapi_url=None)
    # uploads being received at once (the semaphore above only bounds the ones being processed). Bodies are spooled to
    # the state volume, so a body that waits for a slot costs disk, not RAM.
    app.state.inflight = 0
    upload_timeout = float(os.getenv("ATTACH_UPLOAD_TIMEOUT_S", "300") or 300)
    body.sweep(pl.store.root)                          # spools of a previous run (crash, restart) are garbage
    max_inflight = int(os.getenv("ATTACH_MAX_INFLIGHT", "0") or 0) or 3 * int(os.getenv("ATTACH_MAX_PARALLEL", "2") or 2)

    def auth(request: Request) -> None:
        got = request.headers.get("authorization", "")
        if not got.startswith("Bearer ") or not hmac.compare_digest(got[7:].encode(), token.encode()):
            raise HTTPException(401, "unauthorized")

    def owner_of(owner: str) -> str:
        owner = (owner or "").strip()
        if not owner or len(owner) > 128 or any(ord(c) < 32 for c in owner):
            raise HTTPException(400, "owner is required")
        return owner

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok" if pl.av.ping() else "degraded"}

    @app.post("/v1/scan")
    async def scan(request: Request, owner: str = Header("", alias="x-attach-owner"),
                   name: str = Header("", alias="x-attach-name"),
                   sender: str = Header("", alias="x-attach-sender"),
                   channel: str = Header("mail", alias="x-attach-channel"),
                   trust: str = Header("unknown", alias="x-attach-trust"),
                   media_kind: str = Header("file", alias="x-attach-media-kind"),
                   mime: str = Header("", alias="x-attach-mime")) -> Dict[str, Any]:
        auth(request)
        owner, name, sender = owner_of(unquote(owner)), unquote(name), unquote(sender)
        cap = channels.max_bytes_for(unquote(channel)[:20], pl.limits)
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > cap:
            raise HTTPException(413, "too large")
        upload_budget = upload_timeout + (int(cl) / UPLOAD_RATE if cl and cl.isdigit() else 0)   # a 2 GiB body needs longer than 300 s
        if app.state.inflight >= max_inflight:
            raise HTTPException(503, "busy")           # refuse before receiving a body nobody can process yet
        app.state.inflight += 1
        try:
            # The body goes to a spool file on the state volume as it arrives (hashed on the way), never into one
            # buffer: the memory a request needs no longer grows with the file (a 100 MiB share used ~2x that).
            spool = await run_in_threadpool(Spool, pl.store.root)
            try:
                await asyncio.wait_for(_receive(request, spool, cap), timeout=upload_budget)
            except BaseException as e:
                spool.discard()
                if isinstance(e, asyncio.TimeoutError):
                    raise HTTPException(408, "upload too slow") from None
                if isinstance(e, ClientDisconnect):
                    raise HTTPException(400, "upload interrupted") from None
                raise
        finally:
            app.state.inflight -= 1

        def work():
            try:
                if not slots.acquire(timeout=120):
                    raise HTTPException(503, "busy")
                try:
                    return pl.process(owner, name, spool.body(), sender=sender, source=unquote(channel)[:20],
                                      channel=unquote(channel)[:20], trust=unquote(trust)[:10],
                                      media_kind=unquote(media_kind)[:20], mime=unquote(mime)[:100])
                finally:
                    slots.release()
            finally:
                spool.discard()                         # kept only if the pipeline hard-linked it into quarantine

        o = await run_in_threadpool(work)
        return {"mode": o.mode, "verdict": o.verdict, "reason": o.reason, "sha256": o.sha256, "kind": o.kind, "text": o.text, "extract": o.extract,
                "images": [{"mime": i.mime, "width": i.width, "height": i.height,
                            "b64": base64.b64encode(i.data).decode("ascii")} for i in o.images]}

    @app.get("/v1/history")
    def history(request: Request, limit: int = 50,
                owner: str = Header("", alias="x-attach-owner")) -> Dict[str, Any]:
        auth(request)
        return {"items": pl.store.history(owner_of(unquote(owner)), limit)}

    def purge_loop() -> None:
        while True:
            try:
                sweep = getattr(pl.runner, "sweep", None)
                if sweep:
                    sweep()
                body.sweep(pl.store.root, older_than_s=6 * 3600)
                r = pl.store.purge()
                if r["originals"] or r["audit_rows"]:
                    log.info("attachment retention purge: %s", r)
            except Exception:  # noqa: BLE001 - the loop must survive a bad pass
                log.exception("attachment retention purge failed")
            time.sleep(3600)

    if os.getenv("ATTACH_PURGE_LOOP", "1") == "1":
        threading.Thread(target=purge_loop, daemon=True, name="attach-purge").start()
    return app


def app_factory() -> FastAPI:
    return create_app()
