# SPDX-License-Identifier: AGPL-3.0-only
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
    consumers = ["mem0-ingest"]

    # TODO(migrazione): portare qui `_ingest_nextcloud_one`. Due trappole già
    # pagate: `Depth: infinity` viene troncato o rifiutato dai server WebDAV
    # (camminare le collection con `Depth: 1` e una coda), e senza
    # `getlastmodified` nel PROPFIND il distillatore data i documenti al giorno
    # dell'ingest invece che alla loro data reale.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("nextcloud.list: vedi _ingest_nextcloud_one in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("nextcloud.fetch: vedi _ingest_nextcloud_one in mem0-ingest/ingest.py")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Owner from the file's top-level folder, falling back to the account.

        TODO(migrazione): applicare le regole di `user_for_nc`. Con un account
        per persona il proprietario è chi possiede l'account; le regole per
        cartella servono all'account condiviso di famiglia.
        """
        return ref.owner_hint or conn.owner
