# SPDX-License-Identifier: AGPL-3.0-only
"""Open Wearables — sleep, activity and vitals from wearable devices."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Wearables(Connector):
    key = "wearables"
    label = "Open Wearables"
    icon = "❤"
    category = "salute"
    scope = SCOPE_PER_USER
    summary = "Sonno, attività e parametri vitali dai dispositivi indossabili."
    docs = "https://github.com/the-momentum/open-wearables"
    unlocks = "Sleep, activity and vitals in ERI Health and the morning brief."
    order = 40
    provided_by = "mem0-ingest"

    fields = [
        field("url", "URL istanza", "url", required=True, placeholder="http://192.0.2.10:8010"),
        field("token", "API key", "secret", required=True),
        field("user_id", "ID utente sulla piattaforma", "text", required=True),
        field("days", "Giorni da importare", "int", default="21"),
    ]
    env = {"url": "WEARABLES_URL", "token": "WEARABLES_TOKEN",
           "user_id": "WEARABLES_USER_ID", "days": "WEARABLES_DAYS"}
    consumers = ["mem0-ingest"]

    # TODO(migrazione): portare qui `ingest_wearables`. Un DocRef per giornata;
    # `user_id` è l'identificativo sulla piattaforma, non l'utente del Brain.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("wearables.list: vedi ingest_wearables in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("wearables.fetch: vedi ingest_wearables in mem0-ingest/ingest.py")
