# SPDX-License-Identifier: AGPL-3.0-only
"""Paperless-ngx — scanned and archived documents, routed by tag (shared)."""

from .base import Connection, Connector, DocRef, Document, SCOPE_SHARED, field


class Paperless(Connector):
    key = "paperless"
    label = "Paperless-ngx"
    icon = "🗄"
    category = "documenti"
    scope = SCOPE_SHARED
    summary = "Scanned and archived documents, routed by tag."
    docs = "https://docs.paperless-ngx.com/"
    unlocks = "Scanned documents, searchable and quotable in chat."
    order = 100

    fields = [
        field("url", "Instance URL", "url", required=True),
        field("token", "API token", "secret", required=True),
    ]
    env = {"url": "PAPERLESS_URL", "token": "PAPERLESS_TOKEN"}
    routing = {"kind": "tag", "env": "PAPERLESS_TAG_USERS",
               "label": "Paperless tag",
               "help": "A document tagged «maria» goes to the user maria."}
    consumers = ["mem0-ingest"]

    # TODO(migrazione): portare qui `ingest_paperless`. `list()` =
    # `/api/documents/` paginato con `modified` come version; `fetch()` = testo
    # già estratto da Paperless (`content`), niente OCR nostro.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("paperless.list: vedi ingest_paperless in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("paperless.fetch: vedi ingest_paperless in mem0-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the document tags.

        TODO(migrazione): applicare le regole di `user_for_paperless` sui tag in
        `ref.extra["tags"]`; nessuna corrispondenza → utente predefinito.
        """
        return ref.owner_hint or conn.owner
