# SPDX-License-Identifier: AGPL-3.0-only
"""TRIP — trip planner (https://github.com/itskovacs/trip), one account per person.

Not a document source: nothing is ingested. The connector only holds each
person's TRIP API token, which brain-assist sends to the TRIP tool server on
every call made on that person's behalf, in the header TRIP expects
(`X-API-Token`, set by the operator in `MCP_USER_CONNECTORS`, SPEC §640): the
person's trips, places and itineraries, never somebody else's.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Trip(Connector):
    key = "trip"
    label = "TRIP"
    icon = "🧭"
    category = "viaggi"
    scope = SCOPE_PER_USER
    summary = ("Pianificatore di viaggi: ognuno usa il proprio account TRIP "
               "(e quindi i propri viaggi e luoghi).")
    docs = "https://github.com/itskovacs/trip"
    unlocks = "TRIP: your trips, places and itineraries in chat."
    order = 310

    fields = [
        field("url", "URL istanza", "url", placeholder="http://trip:8000",
              help="Facoltativo: il server di strumenti usa l'indirizzo scelto "
                   "dall'amministratore, non questo."),
        field("token", "API token", "secret", required=True,
              help="TRIP → Impostazioni → API token → crea un token."),
    ]
    # Nessun ripiego d'ambiente: il token di una persona non diventa mai quello
    # di un'altra (nemmeno dell'utente primario, a differenza di Mealie).
    env = {}
    consumers = ["brain-assist"]

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("trip: nessun ingestore, solo credenziali per lo strumento TRIP")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("trip: nessun ingestore, solo credenziali per lo strumento TRIP")
