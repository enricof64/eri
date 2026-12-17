# SPDX-License-Identifier: MPL-2.0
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
    provided_by = "eri-brain-ingest"

    fields = [
        field("url", "URL istanza", "url", required=True, placeholder="http://192.0.2.10:8010"),
        field("token", "API key", "secret", required=True),
        field("user_id", "ID utente sulla piattaforma", "text", required=True),
        field("days", "Giorni da importare", "int", default="21"),
    ]
    env = {"url": "WEARABLES_URL", "token": "WEARABLES_TOKEN",
           "user_id": "WEARABLES_USER_ID", "days": "WEARABLES_DAYS"}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("wearables", "ingest_core.sources.feeds:ingest_wearables", 110),
    )

    # TODO(migration): port `ingest_wearables` here. One DocRef per day;
    # `user_id` is the identifier on the platform, not the Brain user.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("wearables.list: vedi ingest_wearables in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("wearables.fetch: vedi ingest_wearables in eri-brain-ingest/ingest.py")
