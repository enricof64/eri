# SPDX-License-Identifier: AGPL-3.0-only
"""FreshRSS — per-user RSS feed reader for ERI News.

Not a document source: nothing is ingested into the RAG. brain-assist reads
the person's FreshRSS for ERI News (SPEC §96): a filtered stream and a curated
morning/evening newsletter.

Protocol: the Fever API of FreshRSS (`/api/fever.php`), with
`api_key = md5("<user>:<api_password>")` sent as a form field. The
credentials are per person.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class FreshRSS(Connector):
    key = "freshrss"
    images = ('freshrss',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 80
    label = "FreshRSS"
    icon = "📰"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Your FreshRSS feeds for ERI News: a filtered stream and a morning/evening newsletter."
    docs = "https://freshrss.github.io/FreshRSS/en/users/06_Mobile_access.html"
    unlocks = "ERI News: the filtered news stream and the curated newsletter."
    order = 151

    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://freshrss:80"),
        field("user", "User", "text", required=True),
        field("api_password", "API password", "secret", required=True,
              help="FreshRSS → Settings → Profile → API password (also enable the API in Administration → Authentication)."),
    ]
    env = {}
    consumers = ["brain-assist"]

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("freshrss: nessun ingestore, lo legge ERI News")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("freshrss: nessun ingestore, lo legge ERI News")
