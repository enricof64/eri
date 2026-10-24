"""Hermes push — outbound webhook for proactive notifications.

L'unico connettore che *scrive verso l'esterno* invece di leggere: non ha
documenti da importare, quindi list/fetch restano non implementate per sempre.
Sta nel catalogo perché condivide tutto il resto — schema dei campi, validazione,
mascheratura del segreto, UI delle impostazioni.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class HermesPush(Connector):
    key = "hermes-push"
    label = "Notifiche push"
    icon = "🔔"
    category = "notifiche"
    scope = SCOPE_PER_USER
    summary = "Recapito delle notifiche proattive (es. WhatsApp via Hermes)."
    docs = "https://github.com/NousResearch/hermes-agent"
    unlocks = "Proactive notifications (reminders, the brief) sent to your phone."
    order = 80

    fields = [
        field("url", "URL webhook", "url", required=True),
        field("secret", "HMAC secret", "secret"),
    ]
    env = {"url": "HERMES_PUSH_URL", "secret": "HERMES_PUSH_SECRET"}
    consumers = ["mem0-api", "mem0-ingest"]

    # TODO: connettore in uscita — se un giorno servirà un'interfaccia `send()`,
    # va aggiunta in base.Connector come opzionale, non simulata con list/fetch.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("hermes-push è un connettore in uscita: non importa documenti")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("hermes-push è un connettore in uscita: non importa documenti")
