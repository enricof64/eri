# SPDX-License-Identifier: AGPL-3.0-only
"""Mealie — recipes, meal plan and shopping list (one account per person).

Not a document source: nothing is ingested. The connector only holds each
person's Mealie API token, which brain-assist hands to the ERI Chef tool server
(chef-agent, SPEC §30.6) on every call made on that person's behalf, so the
agent acts in Mealie as the person who is talking — their household's recipes,
menu and shopping list, never somebody else's.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Mealie(Connector):
    key = "mealie"
    images = ('mealie',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 9000
    label = "Mealie"
    icon = "🍳"
    category = "cucina"
    scope = SCOPE_PER_USER
    summary = ("Ricettario, menu e lista della spesa per ERI Chef. Ognuno usa il "
               "proprio account Mealie (e quindi la propria household).")
    docs = "https://docs.mealie.io/"
    unlocks = "ERI Chef: recipes, meal plan and shopping list in chat."
    order = 170

    fields = [
        field("url", "URL istanza", "url", placeholder="http://mealie:9000",
              help="Lascia vuoto per usare l'istanza predefinita del server. "
                   "ERI Chef accetta solo gli URL che l'amministratore ha autorizzato."),
        field("token", "API token", "secret", required=True,
              help="Mealie → Profilo → API Tokens → crea un token."),
    ]
    # Ripiego storico, SOLO per l'utente primario (stessa regola degli altri
    # connettori per-utente in /v1/internal/connections): il token che prima
    # stava nell'ambiente di chef-agent.
    env = {"token": "MEALIE_TOKEN"}
    consumers = ["brain-assist", "chef-agent"]

    # Nessun ingestore: le credenziali servono a uno strumento, non al RAG.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("mealie: nessun ingestore, solo credenziali per ERI Chef")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("mealie: nessun ingestore, solo credenziali per ERI Chef")
