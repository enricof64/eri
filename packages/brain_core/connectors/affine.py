# SPDX-License-Identifier: MPL-2.0
"""AFFiNE — notes and whiteboards, routed per workspace (shared instance)."""

from .base import Connection, Connector, DocRef, Document, SCOPE_SHARED, field


class AFFiNE(Connector):
    key = "affine"
    images = ('affine',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 3010
    label = "AFFiNE"
    icon = "▦"
    category = "note"
    scope = SCOPE_SHARED
    summary = "Note e lavagne, instradate per workspace."
    docs = "https://affine.pro/"
    unlocks = "AFFiNE notes and whiteboards in search."
    order = 120

    fields = [
        field("url", "URL istanza", "url", required=True),
        field("token", "Token", "secret", required=True),
        field("workspace_id", "Workspace predefinito", "text"),
    ]
    env = {"url": "AFFINE_URL", "token": "AFFINE_TOKEN",
           "workspace_id": "AFFINE_WORKSPACE_ID"}
    routing = {"kind": "workspace", "env": "AFFINE_WS_OWNERS",
               "label": "ID workspace"}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("affine", "ingest_core.sources.affine:ingest_affine", 20),
    )

    # TODO(migration): port `ingest_affine` here. GraphQL API: `list()` =
    # workspaces + documents, `fetch()` = markdown export of a single doc.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("affine.list: vedi ingest_affine in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("affine.fetch: vedi ingest_affine in eri-brain-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the workspace id.

        TODO(migration): apply the map of `user_for_affine`
        (`AFFINE_WS_OWNERS`) to `ref.extra["workspace_id"]`.
        """
        return ref.owner_hint or conn.owner
