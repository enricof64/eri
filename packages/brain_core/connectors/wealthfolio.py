# SPDX-License-Identifier: AGPL-3.0-only
"""Wealthfolio — accounts, holdings and net worth. Source name: `wealth`."""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Wealthfolio(Connector):
    key = "wealthfolio"
    label = "Wealthfolio"
    icon = "€"
    category = "finanza"
    scope = SCOPE_PER_USER
    summary = "Patrimonio, conti e investimenti."
    docs = "https://wealthfolio.app/"
    unlocks = "Net worth, accounts and investments in ERI Finance."
    order = 60

    fields = [
        field("url", "URL istanza", "url", required=True),
        field("password", "Password", "secret", required=True),
    ]
    env = {"url": "WEALTHFOLIO_URL", "password": "WEALTHFOLIO_PASSWORD"}
    # I documenti sono registrati come sorgente `wealth`, non `wealthfolio`:
    # la chiave di catalogo è il servizio, la sorgente è il dominio del dato.
    source = "wealth"
    consumers = ["mem0-api"]

    # TODO(migrazione): oggi è consumato solo da mem0-api (lettura a richiesta),
    # non c'è un ingestore. Implementare list/fetch se e quando il patrimonio
    # dovrà finire nel RAG come snapshot periodico.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("wealthfolio.list: nessun ingestore ancora, solo lettura da mem0-api")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("wealthfolio.fetch: nessun ingestore ancora, solo lettura da mem0-api")
