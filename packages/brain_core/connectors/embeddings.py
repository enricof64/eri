# SPDX-License-Identifier: MPL-2.0
"""The embedding model — chosen once, at installation, and then left alone.

Separate from `llm` on purpose, because the two behave in opposite ways and
putting them on one card would hide the difference.

The generative model can be swapped at any moment: the worst outcome is a
worse summary tomorrow. The embedding model cannot. Every chunk already in the
corpus is a vector of a fixed width produced by one specific model, and search
works by comparing new questions against those vectors. Change the model and
two things break at once: the width may no longer match the column, and even at
equal width the coordinates mean something else — the search returns confident
nonsense instead of failing loudly, which is the worse of the two failures.

So changing this field is a migration, not a setting. It means re-embedding
everything, and this installation holds ~198k chunks at 1024 dimensions
(bge-m3). The UI says so; the code cannot enforce it, because the only honest
enforcement is refusing to serve stale vectors, and the corpus is the user's.

`dims` is declared rather than probed because it must match the pgvector column
created at first boot. Common values: bge-m3 1024 · text-embedding-3-small 1536
· text-embedding-3-large 3072 · nomic-embed-text 768.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_SHARED, field


class Embeddings(Connector):
    key = "embeddings"
    label = "Modello di embedding"
    icon = "🧭"
    category = "ai"
    scope = SCOPE_SHARED
    summary = ("Trasforma i documenti in vettori per la ricerca semantica. "
               "Si sceglie all'installazione: cambiarlo dopo impone di "
               "reindicizzare l'intero corpus.")
    docs = "https://platform.openai.com/docs/guides/embeddings"
    unlocks = "Semantic search over your documents and memories."
    order = 2

    fields = [
        field("base_url", "URL dell'API", "url", required=True,
              placeholder="https://api.openai.com/v1",
              help="Deve finire con /v1. Può essere lo stesso endpoint del "
                   "modello generativo, o un altro."),
        field("api_key", "Chiave API", "secret",
              help="Lasciare vuoto per i server locali che non la richiedono."),
        field("model", "Modello", "text", required=True,
              placeholder="text-embedding-3-small"),
        field("dims", "Dimensioni del vettore", "int", required=True,
              default="1024",
              help="ATTENZIONE: deve corrispondere al modello. Cambiarlo su "
                   "un archivio già indicizzato rende la ricerca inaffidabile "
                   "finché non si reindicizza tutto. bge-m3 = 1024, "
                   "text-embedding-3-small = 1536, -3-large = 3072, "
                   "nomic-embed-text = 768."),
    ]

    env = {"base_url": "EMBED_BASE_URL", "api_key": "EMBED_API_KEY",
           "model": "EMBED_MODEL", "dims": "EMBED_DIMS"}

    consumers = ["eri-brain-api", "eri-brain-ingest", "eri-rag-api"]

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("embeddings non è una sorgente documentale")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("embeddings non è una sorgente documentale")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        raise NotImplementedError("embeddings non è una sorgente documentale")
