# SPDX-License-Identifier: MPL-2.0
"""The generative model — OpenAI, a local server, anything OpenAI-compatible.

This is the one connector that is not a document source. It brings nothing into
the brain: it is the model the brain *thinks with* — distillation of documents
into memories, auto-tagging, summaries, entity extraction for the graph.

It lives in the catalog anyway, and deliberately. Everything the settings UI
needs already comes from these declarations: the form, the validation, the
masking of the key, the fact that only an administrator may touch it, and the
fallback onto the environment when the database has nothing. Writing it as a
connector costs one file; writing it as a special case would cost a form, an
endpoint, a masking rule and a migration path, all of them one-offs.

`scope` is SHARED because the model is a property of the deployment, not of a
person: two users of the same instance think with the same model. Per-user
model choice would mean per-user cost and per-user quality — a product decision
nobody asked for, and it is easy to add later precisely because the scope is a
single declaration.

The endpoint must speak the OpenAI `/v1/chat/completions` protocol, which is
the reason this works with almost anything: OpenAI itself, Anthropic through a
gateway, Ollama, llama.cpp, vLLM, LiteLLM, OpenRouter, Groq. `base_url` is the
part ending in `/v1`; the code appends `/chat/completions`.
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_SHARED, field


class LLM(Connector):
    key = "llm"
    label = "Modello generativo"
    icon = "🧠"
    category = "ai"
    scope = SCOPE_SHARED
    summary = ("Il modello che distilla i documenti in memorie, assegna i tag e "
               "riassume. Qualunque endpoint compatibile con l'API OpenAI: "
               "OpenAI, Ollama, llama.cpp, vLLM, LiteLLM, OpenRouter.")
    docs = "https://platform.openai.com/docs/api-reference/chat"
    unlocks = "Turns your documents into memories, tags and summaries."
    order = 1

    fields = [
        field("base_url", "URL dell'API", "url", required=True,
              placeholder="https://api.openai.com/v1",
              help="Deve finire con /v1. Per un modello locale: "
                   "http://localhost:11434/v1 (Ollama) o http://localhost:8080/v1 "
                   "(llama.cpp)."),
        field("api_key", "Chiave API", "secret",
              help="Lasciare vuoto per i server locali che non la richiedono."),
        field("model", "Modello", "text", required=True,
              placeholder="gpt-4o-mini",
              help="Il nome esatto atteso dall'endpoint."),
        field("distill_model", "Modello per la distillazione", "text",
              help="Facoltativo. Se vuoto usa il modello qui sopra. Utile per "
                   "affidare il lavoro di volume a un modello più economico."),
        field("autotag_model", "Modello per i tag", "text",
              help="Facoltativo. Come sopra: l'assegnazione dei tag è la "
                   "chiamata più frequente e la meno esigente."),
    ]

    # Fallback on the environment: an installation that configures the model via
    # variables today keeps working identically until someone opens the panel.
    # It is the same contract as the other connectors — registry first,
    # environment after — and it holds for both eri-brain-api and eri-brain-ingest.
    env = {"base_url": "LLM_BASE_URL", "api_key": "LLM_API_KEY",
           "model": "LLM_MODEL", "distill_model": "DISTILL_MODEL",
           "autotag_model": "AUTOTAG_MODEL"}

    consumers = ["eri-brain-api", "eri-brain-ingest"]

    # It is not a document source: the ingest pipeline never queries it.
    # `by_source` does not index it because it declares no `source`.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("llm non è una sorgente documentale")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("llm non è una sorgente documentale")

    def owner(self, conn: Connection, ref: DocRef) -> str:
        raise NotImplementedError("llm non è una sorgente documentale")
