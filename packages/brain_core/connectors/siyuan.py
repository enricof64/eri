# SPDX-License-Identifier: AGPL-3.0-only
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
    # Nessun `env` nel routing: i taccuini si configurano dalla UI, uno per uno,
    # perché ognuno decide anche se distillare memorie.
    routing = {"kind": "notebook", "label": "Taccuino",
               "help": "Si configura taccuino per taccuino, con la possibilità "
                       "di attivare la distillazione in memorie."}
    consumers = ["mem0-api", "mem0-ingest"]

    # TODO(migrazione): portare qui `ingest_siyuan`. `list()` = query SQL su
    # `/api/query/sql` per i documenti dei taccuini abilitati, con `updated`
    # come version; `fetch()` = export markdown del blocco.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("siyuan.list: vedi ingest_siyuan in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("siyuan.fetch: vedi ingest_siyuan in mem0-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the notebook the document lives in.

        TODO(migrazione): leggere la mappa taccuino → utente dalla configurazione
        di routing salvata dalla UI.
        """
        return ref.owner_hint or conn.owner
