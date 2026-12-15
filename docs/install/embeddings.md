# Embeddings: getting to 1024 dimensions

*Design: SPEC §830.1.*

ERI stores one vector of **1024 numbers** per chunk (`vector(1024)` in the
database). The reference model is `bge-m3`. The model is chosen once: vectors of
two models cannot be mixed, so changing it later means indexing everything again.
This page is for the day your endpoint does not serve `bge-m3`.

Pick one path **before** the first document is indexed.

| You have | Do this | Cost |
|---|---|---|
| an endpoint that serves bge-m3 (Ollama, llama.cpp, vLLM, LiteLLM, a hosted provider that has it) | nothing: `EMBED_MODEL=bge-m3` | none |
| an OpenAI key | `EMBED_MODEL=text-embedding-3-small` (or `-large`) | the provider's price per token |
| nothing that embeds | `./install.sh --with-embeddings` | ~1 GB download, ~1.5 GB RAM, CPU, no account |
| a provider whose embeddings API accepts a `dimensions` parameter (Voyage, Cohere v3 through a compatible endpoint, …) | `EMBED_MODEL=<name>` and `EMBED_DIMENSIONS_MODE=api` | the provider's price; check its docs that 1024 is an allowed value |
| a model trained for truncation (Matryoshka) that cannot take `dimensions` | `EMBED_DIMENSIONS_MODE=truncate` | none, but only valid for such models |

## What ERI does with `dimensions`

`EMBED_DIMENSIONS_MODE` (in `.env`; unset = `auto`):

- `auto` (default): sends `dimensions: 1024` to the embeddings API **only** for
  `text-embedding-3-*` (with or without a provider prefix such as `openai/`),
  the models OpenAI documents as accepting it. Any other model gets the request it
  always got: nothing changes for `bge-m3`.
- `api`: always sends `dimensions: 1024`. Use it when you know your provider supports it.
  ERI does not guess for you: a provider that rejects the parameter answers HTTP 400/422
  and the installer says so.
- `truncate`: never sends it; cuts the vector to its first 1024 numbers and normalises
  it to length 1. **Only for models built for this** (Matryoshka representation
  learning). On any other model the cut vector is meaningless and the search returns
  plausible nonsense.
- `off`: never sends it, never cuts: the model must answer 1024 numbers itself.

A vector that still is not 1024 numbers is **refused** with the fix in the message, both
by the installer's smoke test and by `eri-rag-api` / `eri-brain-api` at run time, instead of
reaching the database as an obscure error. A narrower vector is never padded.

`EMBED_DIMENSIONS` exists for completeness and must be `1024` (or unset): the database
columns are 1024 wide, other widths need a fresh database and are not supported yet.

## The bundled embedder

`./install.sh --with-embeddings` starts the same `models` service as
[`--with-models`](models.md), loaded with `bge-m3` alone (Q8_0 build, MIT, 0.63 GB), on the
CPU, on the internal network only. Your chat model stays where it is. It is **opt-in**
and not part of `core` because it adds a ~1.5 GB RAM container, a download from
Hugging Face and an image pulled from the llama-swap project; the images are pinned
by tag and digest in `docker-compose.models.yml`. The installer offers it when you answer
«a small bge-m3 on this machine» to the embeddings question of a new install.

The first embedding request after a cold start is slow while the model loads.

## Already indexed something?

Do not change `EMBED_MODEL`. If you must, re-index: see
[backup-restore.md](../deploy/backup-restore.md). The installer never re-embeds an existing
database, and never asks the embeddings question again once one exists.
