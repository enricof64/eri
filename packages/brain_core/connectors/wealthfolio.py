# SPDX-License-Identifier: MPL-2.0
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
    # Documents are recorded under the source `wealth`, not `wealthfolio`:
    # the catalog key is the service, the source is the data's domain.
    source = "wealth"
    consumers = ["eri-brain-api"]
    # The `/v1/ask` finance layer (only served while the legacy core feed is on, see
    # docs/operate/legacy-core-feeds.md). The words come from the connector, per language.
    ask_layer = "finance"
    ask_terms = {
        "en": ("worth", "portfolio", "etf", "wealthfolio"),
        "it": ("patrimonio", "portafoglio", "soldi", "conto", "conti",
               "investimenti", "investimento", "finanze", "finanza",
               "risparmi", "risparmio", "borsa", "azioni",
               "netto", "valore", "banca", "liquidità", "spese", "spesa", "speso",
               "movimenti", "transazioni", "uscite", "entrate", "dividendi"),
    }
    ask_detail_terms = {
        "it": ("spese", "spesa", "speso", "movimenti", "transazioni",
               "uscite", "entrate", "dividendi", "pagato", "comprato"),
    }

    # TODO(migration): today it is consumed only by eri-brain-api (read on demand);
    # there is no ingestor. Implement list/fetch if and when net worth has to
    # end up in the RAG as a periodic snapshot.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("wealthfolio.list: nessun ingestore ancora, solo lettura da eri-brain-api")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("wealthfolio.fetch: nessun ingestore ancora, solo lettura da eri-brain-api")
