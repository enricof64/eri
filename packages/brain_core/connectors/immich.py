# SPDX-License-Identifier: MPL-2.0
"""Immich — photo metadata (places, people, captions), one document per day."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Immich(Connector):
    key = "immich"
    images = ('immich-server', 'immich-app')      # discovery: container image names that mean this service (install/discover.py)
    default_port = 2283
    label = "Immich"
    icon = "📷"
    category = "foto"
    scope = SCOPE_PER_USER
    summary = "Metadati delle foto giorno per giorno: luoghi, persone, didascalie."
    docs = "https://immich.app/"
    unlocks = "Places, people and captions of your photos in search and the journal."
    order = 30
    provided_by = "eri-brain-ingest"

    fields = [
        field("url", "URL istanza", "url", required=True, placeholder="http://192.0.2.10:2283"),
        field("token", "API key", "secret", required=True,
              help="Immich → Account → API Keys."),
        field("days", "Giorni da importare", "int", default="45"),
    ]
    env = {"url": "IMMICH_URL", "token": "IMMICH_API_KEY", "days": "IMMICH_DAYS"}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("immich", "ingest_core.sources.immich:ingest_immich", 90),
    )

    # TODO(migration): port `_ingest_immich_one` here. Careful:
    # `/api/search/metadata` omits exif and people unless `withExif`/`withPeople`
    # is passed, and it is paginated at 1000.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("immich.list: vedi _ingest_immich_one in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("immich.fetch: vedi _ingest_immich_one in eri-brain-ingest/ingest.py")
