# SPDX-License-Identifier: AGPL-3.0-only
"""Monica CRM — contacts, notes, reminders (one account per person)."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Monica(Connector):
    key = "monica"
    images = ('monica',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 80
    label = "Monica CRM"
    icon = "☺"
    category = "contatti"
    scope = SCOPE_PER_USER
    summary = "Contatti, note, ricorrenze e promemoria personali."
    docs = "https://www.monicahq.com/"
    unlocks = "Contacts, birthdays and notes about people, in chat and in People."
    order = 10

    fields = [
        field("url", "URL istanza", "url", placeholder="http://monica:80",
              help="Lascia vuoto per usare l'istanza predefinita del server."),
        field("token", "API token", "secret", required=True,
              help="Monica → Impostazioni → API → crea un token."),
        field("dav_email", "Monica login e-mail", "text", placeholder="alice@example.com",
              help="Only for the address-book sync (CardDAV connector): the e-mail you log in to Monica "
                   "with. The token is the CardDAV password."),
    ]
    env = {"url": "MONICA_URL", "token": "MONICA_TOKEN"}
    consumers = ["mem0-api", "mem0-ingest"]

    # TODO(migration): port the logic of `ingest_monica` /
    # `link_photos_to_monica` in mem0-ingest/ingest.py here. `list()` = contacts
    # (`/api/contacts`, paginated, `updated_at` as the version); `fetch()` =
    # contact card + notes + activities.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("monica.list: vedi ingest_monica in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("monica.fetch: vedi ingest_monica in mem0-ingest/ingest.py")
