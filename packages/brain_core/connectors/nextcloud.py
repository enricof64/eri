# SPDX-License-Identifier: MPL-2.0
"""Nextcloud — files and folders over WebDAV, one account per person."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Nextcloud(Connector):
    key = "nextcloud"
    images = ('nextcloud',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 80
    label = "Nextcloud"
    icon = "☁"
    category = "documenti"
    scope = SCOPE_PER_USER
    summary = ("File e cartelle del proprio account. Le regole per cartella "
               "restano utili su un account condiviso di famiglia.")
    docs = "https://nextcloud.com/"
    unlocks = "Your files in search, «save this to my cloud» and notes; tasks and calendar reuse its login."
    order = 90

    fields = [
        field("url", "URL server", "url", required=True),
        field("user", "Utente", "text", required=True),
        field("password", "Password app", "secret", required=True,
              help="Nextcloud → Sicurezza → password applicazione."),
        field("path", "Cartella radice", "text", default="/"),
    ]
    env = {"url": "NEXTCLOUD_URL", "user": "NEXTCLOUD_USER",
           "password": "NEXTCLOUD_PASSWORD", "path": "NEXTCLOUD_INGEST_PATH"}
    routing = {"kind": "folder", "env": "NC_USER_RULES",
               "label": "Cartella di primo livello",
               "help": "Es. la cartella «Alice» assegna i suoi file a alice. "
                       "Tutto il resto va all'utente predefinito."}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("nextcloud", "ingest_core.sources.nextcloud:ingest_nextcloud", 30),
        ("notes", "ingest_core.sources.notes:ingest_notes", 60),
    )

    # TODO(migration): port `_ingest_nextcloud_one` here. Two traps already
    # paid for: `Depth: infinity` is truncated or refused by WebDAV servers
    # (walk the collections with `Depth: 1` and a queue), and without
    # `getlastmodified` in the PROPFIND the distiller dates documents to the
    # day of the ingest instead of their real date.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("nextcloud.list: vedi _ingest_nextcloud_one in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("nextcloud.fetch: vedi _ingest_nextcloud_one in eri-brain-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the file's top-level folder, falling back to the account.

        TODO(migration): apply the rules of `user_for_nc`. With one account
        per person the owner is whoever owns the account; the per-folder
        rules are for the shared family account.
        """
        return ref.owner_hint or conn.owner
