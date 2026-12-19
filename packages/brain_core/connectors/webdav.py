# SPDX-License-Identifier: MPL-2.0
"""WebDAV — files and folders on any WebDAV (RFC 4918) server, one account per person.

The generic file provider: SFTPGo, rclone serve webdav, Apache mod_dav, a NAS, ownCloud/OpenCloud. Nextcloud has its own
connector (its extras and its history); a server must be linked ONCE, either as `nextcloud` or as `webdav`: linking it
twice would index every file twice (the ingest refuses it). The access code is `brain_core.files` (`WebDavStore`).
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class WebDav(Connector):
    key = "webdav"
    default_port = 80
    label = "WebDAV"
    icon = "📁"
    category = "documenti"
    scope = SCOPE_PER_USER
    summary = ("File e cartelle su un server WebDAV qualsiasi (SFTPGo, NAS, rclone, Apache). "
               "Per Nextcloud usa il collegamento Nextcloud.")
    docs = "https://www.rfc-editor.org/rfc/rfc4918"
    unlocks = "Your files in search, «save this to my cloud», project folders and agent backups, without Nextcloud."
    order = 91

    fields = [
        field("url", "URL della cartella WebDAV", "url", required=True,
              help="L'indirizzo della TUA cartella radice, come lo mostra il server (non l'indirizzo del sito)."),
        field("user", "Utente", "text", required=True),
        field("password", "Password", "secret", required=True),
        field("flavor", "Tipo di server", "text", default="generic",
              help="generic (predefinito) oppure owncloud se l'indirizzo è quello del sito e i file stanno sotto /remote.php/dav/files/<utente>."),
        field("path", "Cartella da indicizzare", "text", default="/"),
    ]
    env: dict = {}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (("webdav", "ingest_core.sources.webdav:ingest_webdav", 31),)

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("webdav.list: vedi ingest_core/sources/webdav.py in eri-brain-ingest")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("webdav.fetch: vedi ingest_core/sources/webdav.py in eri-brain-ingest")
