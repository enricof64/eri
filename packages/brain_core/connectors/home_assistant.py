# SPDX-License-Identifier: AGPL-3.0-only
"""Home Assistant — the house, with each person's own HA account.

Not a document source: nothing is ingested. The connector holds each person's
Home Assistant URL and long-lived access token. brain-assist's home tools
(home_state, home_control, camera_look — SPEC §31.3) use the token of the
person acting, so Home Assistant itself decides what they may see and control:
access control lives in the service, not in Second Brain.

The legacy `HA_URL`/`HA_TOKEN` live in brain-assist's environment and are a
fallback there for the primary user only (no `env` mapping here: mem0-api does
not hold them). Anybody else without this connector is told to link it.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class HomeAssistant(Connector):
    key = "home_assistant"
    images = ('home-assistant', 'homeassistant')      # discovery: container image names that mean this service (install/discover.py)
    default_port = 8123
    label = "Home Assistant"
    icon = "⌂"
    category = "casa"
    scope = SCOPE_PER_USER
    summary = ("Luci, clima, sensori e telecamere per ERI, con il TUO utente Home Assistant: "
               "vedi e comandi solo ciò che il tuo account può.")
    docs = "https://www.home-assistant.io/docs/authentication/#your-account-profile"
    unlocks = "Lights, climate, sensors and cameras from chat and voice."
    order = 180
    testable = True
    provided_by = "brain-assist"

    fields = [
        field("url", "URL istanza", "url", placeholder="http://homeassistant:8123",
              help="Lascia vuoto per usare l'istanza di casa configurata sul server. Un altro "
                   "indirizzo funziona solo se l'amministratore l'ha autorizzato."),
        field("token", "Token di accesso a lunga durata", "secret", required=True,
              help="Home Assistant → il tuo profilo (in basso a sinistra) → Sicurezza → Token "
                   "di accesso a lunga durata → Crea token."),
    ]
    consumers = ["brain-assist"]

    def probe(self, cfg: dict):
        url, token = (cfg.get("url") or "").rstrip("/"), cfg.get("token") or ""
        if not (url and token):
            return None
        return {"method": "GET", "url": f"{url}/api/", "headers": {"Authorization": f"Bearer {token}"}}

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("home_assistant: nessun ingestore, solo credenziali per gli strumenti di casa")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("home_assistant: nessun ingestore, solo credenziali per gli strumenti di casa")
