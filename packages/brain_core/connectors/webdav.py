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
    summary = ("Files and folders on any WebDAV server (SFTPGo, a NAS, rclone, Apache). "
               "For Nextcloud use the Nextcloud connector.")
    docs = "https://www.rfc-editor.org/rfc/rfc4918"
    unlocks = "Your files in search, «save this to my cloud», project folders and agent backups, without Nextcloud."
    order = 91

    fields = [
        field("url", "WebDAV folder URL", "url", required=True,
              help="The address of YOUR root folder as the server shows it (not the address of the site)."),
        field("user", "User", "text", required=True),
        field("password", "Password", "secret", required=True),
        field("flavor", "Server type", "text", default="generic",
              help="generic (default), or owncloud when the address is the site's and the files live under /remote.php/dav/files/<user>."),
        field("path", "Folder to index", "text", default="/"),
    ]
    env: dict = {}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (("webdav", "ingest_core.sources.webdav:ingest_webdav", 31),)

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("webdav.list: vedi ingest_core/sources/webdav.py in eri-brain-ingest")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("webdav.fetch: vedi ingest_core/sources/webdav.py in eri-brain-ingest")
