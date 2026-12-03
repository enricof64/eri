# SPDX-License-Identifier: AGPL-3.0-only
"""Jellyfin — films and series, with each person's own Jellyfin user.

Not a document source: nothing is ingested. The connector holds each person's
Jellyfin credentials; brain-assist hands them to the ERI media tool server
(media-agent, SPEC §31.4) on every call made on that person's behalf, so the
agent works in Jellyfin as that user (their libraries, their permissions).

Either an API key / access token, or username + password (media-agent then logs
in as that user and keeps the session token in memory). The legacy
`JELLYFIN_URL`/`JELLYFIN_KEY` live in media-agent's environment and are a
fallback there for the primary user only.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Jellyfin(Connector):
    key = "jellyfin"
    images = ('jellyfin',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 8096
    label = "Jellyfin"
    icon = "▶"
    category = "media"
    scope = SCOPE_PER_USER
    summary = ("Film e serie per ERI media, con il TUO utente Jellyfin: vedi solo le librerie "
               "e le azioni che il tuo account può.")
    docs = "https://jellyfin.org/docs/general/server/users/"
    unlocks = "Films and series: ask what is new and what to watch (ERI media)."
    order = 190
    testable = True
    provided_by = "media-agent"

    fields = [
        field("url", "URL istanza", "url", placeholder="http://jellyfin:8096",
              help="Lascia vuoto per usare l'istanza del server."),
        field("api_key", "Chiave API o token", "secret",
              help="Facoltativa se indichi utente e password. Una chiave API (Dashboard → Chiavi "
                   "API) vale per tutto il server: usala solo se sei amministratore di Jellyfin."),
        field("username", "Utente", "text",
              help="Il tuo nome utente Jellyfin: ERI accede come te (consigliato)."),
        field("password", "Password", "secret"),
    ]
    consumers = ["brain-assist", "media-agent"]

    def probe(self, cfg: dict):
        url = (cfg.get("url") or "").rstrip("/")
        if not url:
            return None
        if cfg.get("api_key"):
            return {"method": "GET", "url": f"{url}/System/Info",
                    "headers": {"X-Emby-Token": cfg["api_key"]}}
        if cfg.get("username"):
            return {"method": "POST", "url": f"{url}/Users/AuthenticateByName",
                    "headers": {"Authorization": 'MediaBrowser Client="Second Brain", '
                                'Device="Moduli collegati", DeviceId="second-brain-probe", '
                                'Version="1"'},
                    "json": {"Username": cfg["username"], "Pw": cfg.get("password") or ""}}
        return None

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("jellyfin: nessun ingestore, solo credenziali per ERI media")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("jellyfin: nessun ingestore, solo credenziali per ERI media")
