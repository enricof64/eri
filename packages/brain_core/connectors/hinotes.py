# SPDX-License-Identifier: AGPL-3.0-only
"""HiNotes — recordings and transcripts from the HiDock voice recorder."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class HiNotes(Connector):
    key = "hinotes"
    label = "HiNotes"
    icon = "🎙"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Registrazioni e trascrizioni dal registratore HiDock."
    docs = "https://www.hidock.com/"
    unlocks = "Your voice recordings, transcribed and searchable."
    order = 50
    provided_by = "mem0-ingest"

    fields = [
        field("url", "URL istanza", "url", required=True),
        field("email", "Email", "text", required=True),
        field("password", "Password", "secret", required=True),
    ]
    env = {"url": "HINOTES_URL", "email": "HINOTES_EMAIL", "password": "HINOTES_PASSWORD"}
    consumers = ["mem0-ingest"]

    # TODO(migrazione): portare qui `ingest_hinotes`. Autenticazione a sessione
    # (login email/password → token), quindi il login va fatto una volta in
    # `list()` e il token passato in `ref.extra`, non rifatto per ogni fetch.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("hinotes.list: vedi ingest_hinotes in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("hinotes.fetch: vedi ingest_hinotes in mem0-ingest/ingest.py")
