# SPDX-License-Identifier: AGPL-3.0-only
"""Dawarich — GPS location timeline, aggregated one document per day."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Dawarich(Connector):
    key = "dawarich"
    label = "Dawarich"
    icon = "🌍"
    category = "posizione"
    scope = SCOPE_PER_USER
    summary = "Cronologia degli spostamenti: dove sei stato e quando."
    docs = "https://dawarich.app/"
    unlocks = "Questions like «where was I last Tuesday?» and the Map."
    order = 20

    fields = [
        field("url", "URL istanza", "url", required=True, placeholder="http://192.0.2.10:3750"),
        field("token", "API key", "secret", required=True,
              help="Dawarich → Account → API key."),
        field("host", "Host header", "text", placeholder="dawarich.example.org",
              help="Serve solo se Dawarich sta dietro a un reverse proxy."),
        field("days", "Giorni da importare", "int", default="60"),
    ]
    env = {"url": "DAWARICH_URL", "token": "DAWARICH_TOKEN",
           "host": "DAWARICH_HOST", "days": "DAWARICH_DAYS"}
    consumers = ["mem0-api", "mem0-ingest"]

    # TODO(migrazione): portare qui `_ingest_dawarich_one`. `list()` = un DocRef
    # per giornata (`dawarich-<YYYY-MM-DD>`) ricavato da `/api/v1/visits`;
    # `fetch()` = riga dei luoghi visitati con le durate, aree da `/api/v1/areas`.
    # La finestra incrementale e la cancellazione degli obsoleti NON vanno qui:
    # sono della pipeline (`stale_in_window`).
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("dawarich.list: vedi _ingest_dawarich_one in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("dawarich.fetch: vedi _ingest_dawarich_one in mem0-ingest/ingest.py")
