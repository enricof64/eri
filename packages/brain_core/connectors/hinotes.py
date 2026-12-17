# SPDX-License-Identifier: MPL-2.0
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
    provided_by = "eri-brain-ingest"

    fields = [
        field("url", "URL istanza", "url", required=True),
        field("email", "Email", "text", required=True),
        field("password", "Password", "secret", required=True),
    ]
    env = {"url": "HINOTES_URL", "email": "HINOTES_EMAIL", "password": "HINOTES_PASSWORD"}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("hinotes", "ingest_core.sources.feeds:ingest_hinotes", 40),
    )

    # TODO(migration): port `ingest_hinotes` here. Session authentication
    # (email/password login → token), so log in once in `list()` and pass the
    # token in `ref.extra` instead of redoing it for every fetch.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("hinotes.list: vedi ingest_hinotes in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("hinotes.fetch: vedi ingest_hinotes in eri-brain-ingest/ingest.py")
