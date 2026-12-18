# SPDX-License-Identifier: MPL-2.0
"""SiYuan — personal wiki, routed per notebook (shared instance)."""

from .base import Connection, Connector, DocRef, Document, SCOPE_SHARED, field


class SiYuan(Connector):
    key = "siyuan"
    images = ('siyuan',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 6806
    label = "SiYuan"
    icon = "📚"
    category = "wiki"
    scope = SCOPE_SHARED
    summary = ("Wiki personale. L'instradamento è per taccuino, e ogni "
               "taccuino decide se produrre anche memorie.")
    docs = "https://b3log.org/siyuan/en/"
    unlocks = "Your SiYuan wiki in search and memory."
    order = 110

    fields = [
        field("url", "URL istanza", "url", required=True, placeholder="http://siyuan:6806"),
        field("token", "API token", "secret", required=True),
    ]
    env = {"url": "SIYUAN_URL", "token": "SIYUAN_TOKEN"}
    # No `env` in the routing: notebooks are configured from the UI, one by one,
    # because each one also decides whether to distil memories.
    routing = {"kind": "notebook", "label": "Taccuino",
               "help": "Si configura taccuino per taccuino, con la possibilità "
                       "di attivare la distillazione in memorie."}
    consumers = ["eri-brain-api", "eri-brain-ingest"]
    ingest_sources = (
        ("siyuan", "ingest_core.sources.notes:ingest_siyuan", 50),
    )

    # TODO(migration): port `ingest_siyuan` here. `list()` = SQL query on
    # `/api/query/sql` for the documents of the enabled notebooks, with `updated`
    # as the version; `fetch()` = markdown export of the block.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("siyuan.list: vedi ingest_siyuan in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("siyuan.fetch: vedi ingest_siyuan in eri-brain-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the notebook the document lives in.

        TODO(migration): read the notebook → user map from the routing
        configuration saved by the UI.
        """
        return ref.owner_hint or conn.owner
