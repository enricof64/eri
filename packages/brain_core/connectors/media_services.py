# SPDX-License-Identifier: AGPL-3.0-only
"""Download and media-management services used by ERI media (media-agent).

Radarr, Sonarr, Prowlarr, SABnzbd, Deluge, Aurral, slskd, Jellyseerr and
Audiobookshelf have no per-person accounts worth the name: one API key (or one
web password) for the whole service. The rule (SPEC §31.4) is still per person:
each person may hold their own entry here, containing the key the administrator
chose to give them; brain-assist passes it to media-agent only on calls made
for that person. Without an entry, the tools over that service are unavailable
to them ("collega il tuo account X nei moduli collegati"), never silently run
with the administrator's key. Navidrome does have per-person users.

Not document sources: nothing is ingested. The legacy keys (`RADARR_KEY`,
`SAB_KEY`, …) live in media-agent's environment and are a fallback there for
the primary user only, so there is no `env` mapping here.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_KEY_HELP = ("La chiave che ti ha dato l'amministratore (nel servizio: Impostazioni → "
             "Generale → Chiave API). Dà accesso all'intero servizio.")


class _MediaService(Connector):
    """Credential-only connector for ERI media. `key` empty: not registered.
    `status_path` + `key_header`: the «Prova» request (an authenticated
    status call); services that need more override `probe`."""
    category = "media"
    scope = SCOPE_PER_USER
    consumers = ["brain-assist", "media-agent"]
    provided_by = "media-agent"
    status_path = ""
    key_header = "X-Api-Key"
    testable = True

    def probe(self, cfg: dict):
        url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key") or ""
        if not (self.status_path and url and key):
            return None
        value = f"Bearer {key}" if self.key_header == "Authorization" else key
        return {"method": "GET", "url": url + self.status_path, "headers": {self.key_header: value}}

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError(f"{self.key}: nessun ingestore, solo credenziali per ERI media")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError(f"{self.key}: nessun ingestore, solo credenziali per ERI media")


def _url(placeholder: str) -> dict:
    return field("url", "URL istanza", "url", placeholder=placeholder,
                 help="Lascia vuoto per usare l'istanza del server.")


def _key(help_: str = _KEY_HELP) -> dict:
    return field("api_key", "Chiave API", "secret", required=True, help=help_)


class Radarr(_MediaService):
    key = "radarr"
    label = "Radarr"
    icon = "R"
    summary = "Film: ricerca, aggiunta, download e libreria per ERI media."
    docs = "https://wiki.servarr.com/radarr"
    unlocks = "Search and add films from chat (ERI media)."
    order = 200
    status_path = "/api/v3/system/status"
    fields = [_url("http://radarr:7878"), _key()]


class Sonarr(_MediaService):
    key = "sonarr"
    label = "Sonarr"
    icon = "S"
    summary = "Serie TV: ricerca, stagioni, episodi e download per ERI media."
    docs = "https://wiki.servarr.com/sonarr"
    unlocks = "Search and add series from chat (ERI media)."
    order = 210
    status_path = "/api/v3/system/status"
    fields = [_url("http://sonarr:8989"), _key()]


class Prowlarr(_MediaService):
    key = "prowlarr"
    label = "Prowlarr"
    icon = "P"
    summary = "Indexer Usenet/torrent: ricerca delle release per ERI media."
    docs = "https://wiki.servarr.com/prowlarr"
    unlocks = "Release search across your indexers (ERI media)."
    order = 220
    status_path = "/api/v1/system/status"
    fields = [_url("http://prowlarr:9696"), _key()]


class Sabnzbd(_MediaService):
    key = "sabnzbd"
    label = "SABnzbd"
    icon = "⇣"
    summary = "Download Usenet: coda, falliti, pausa e invio NZB per ERI media."
    docs = "https://sabnzbd.org/wiki/"
    unlocks = "Your Usenet download queue in chat (ERI media)."
    order = 230
    fields = [_url("http://sabnzbd:8080"),
              _key("La chiave che ti ha dato l'amministratore (SABnzbd → Config → General → API Key).")]

    def probe(self, cfg: dict):
        url, key = (cfg.get("url") or "").rstrip("/"), cfg.get("api_key") or ""
        if not (url and key):
            return None
        return {"method": "GET", "url": f"{url}/api",
                "params": {"mode": "queue", "limit": "1", "output": "json", "apikey": key}}

    def probe_ok(self, status: int, body) -> bool:
        # SABnzbd answers 200 {"error": "API Key Incorrect"} to a wrong key
        return 200 <= status < 300 and isinstance(body, dict) and "error" not in body


class Deluge(_MediaService):
    key = "deluge"
    label = "Deluge"
    icon = "D"
    summary = "Torrent: stato, pausa, ripresa e rimozione per ERI media."
    docs = "https://deluge-torrent.org/"
    unlocks = "Torrent status and control in chat (ERI media)."
    order = 240
    fields = [_url("http://deluge:8112"),
              field("password", "Password della web UI", "secret", required=True,
                    help="La password della web UI di Deluge, se l'amministratore te l'ha data.")]

    def probe(self, cfg: dict):
        url, pw = (cfg.get("url") or "").rstrip("/"), cfg.get("password") or ""
        if not (url and pw):
            return None
        return {"method": "POST", "url": f"{url}/json",
                "json": {"method": "auth.login", "params": [pw], "id": 1}}

    def probe_ok(self, status: int, body) -> bool:
        return 200 <= status < 300 and isinstance(body, dict) and body.get("result") is True


class Aurral(_MediaService):
    key = "aurral"
    label = "Aurral (musica)"
    icon = "♪"
    summary = "Musica: ricerca e download di album e brani (Aurral, sopra Lidarr) per ERI media."
    docs = "https://wiki.servarr.com/lidarr"
    unlocks = "Search and download music from chat (ERI media)."
    order = 250
    testable = False        # no documented status endpoint: the first ERI media call tells
    fields = [_url("http://aurral:3050"), _key("La chiave API di Aurral che ti ha dato l'amministratore.")]


class Slskd(_MediaService):
    key = "slskd"
    label = "slskd (Soulseek)"
    icon = "~"
    summary = "Download Soulseek della musica per ERI media."
    docs = "https://github.com/slskd/slskd"
    unlocks = "Soulseek music downloads from chat (ERI media)."
    order = 260
    status_path = "/api/v0/application"
    fields = [_url("http://slskd:5030"), _key("La chiave API di slskd che ti ha dato l'amministratore.")]


class Navidrome(_MediaService):
    key = "navidrome"
    label = "Navidrome"
    icon = "N"
    summary = "La tua musica e le tue playlist su Navidrome, con il TUO utente."
    docs = "https://www.navidrome.org/docs/"
    unlocks = "Your music and playlists in chat."
    order = 270
    fields = [_url("http://navidrome:4533"),
              field("username", "Utente", "text", required=True),
              field("password", "Password", "secret", required=True)]

    def probe(self, cfg: dict):
        import hashlib
        import secrets
        url, user, pw = ((cfg.get("url") or "").rstrip("/"), cfg.get("username") or "",
                         cfg.get("password") or "")
        if not (url and user and pw):
            return None
        salt = secrets.token_hex(6)
        return {"method": "GET", "url": f"{url}/rest/ping.view",
                "params": {"u": user, "s": salt, "t": hashlib.md5((pw + salt).encode()).hexdigest(),
                           "v": "1.16.1", "c": "second-brain", "f": "json"}}

    def probe_ok(self, status: int, body) -> bool:
        # Subsonic: always 200, the outcome is in the body
        r = (body or {}).get("subsonic-response") if isinstance(body, dict) else None
        return 200 <= status < 300 and isinstance(r, dict) and r.get("status") == "ok"


class Jellyseerr(_MediaService):
    key = "jellyseerr"
    label = "Jellyseerr"
    icon = "?"
    summary = "Richieste di film e serie per ERI media."
    docs = "https://docs.jellyseerr.dev/"
    unlocks = "Request films and series from chat."
    order = 280
    status_path = "/api/v1/auth/me"
    fields = [_url("http://jellyseerr:5055"),
              _key("La chiave API di Jellyseerr che ti ha dato l'amministratore (Impostazioni → Generale).")]


class Audiobookshelf(_MediaService):
    key = "audiobookshelf"
    label = "Audiobookshelf"
    icon = "A"
    summary = "Audiolibri: ricerca, avanzamento e scansioni con il TUO utente Audiobookshelf."
    docs = "https://www.audiobookshelf.org/docs"
    unlocks = "Audiobooks and listening progress in chat."
    order = 290
    status_path = "/api/me"
    key_header = "Authorization"
    fields = [_url("http://audiobookshelf:80"),
              _key("Audiobookshelf → Impostazioni → Utenti → il tuo utente → token API.")]
