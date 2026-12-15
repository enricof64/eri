# Contesto di build: la RADICE del repository, non questa directory.
#   docker build -f eri-brain-api/Dockerfile .
# È obbligatorio: il codice (server.py e brain_api/) importa rest_auth (shared/) e
# brain_core (packages/).
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# I requirements PRIMA del codice: è questo che rende cache-hit il layer di
# pip install a ogni modifica del codice. Invertire i due COPY significa
# reinstallare tutte le dipendenze a ogni commit.
COPY eri-brain-api/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

# Poi il codice, dal meno volatile al più volatile.
# brain_api/__init__.py fa sys.path.insert(0, "/app/packages"): il percorso è
# quello e non un altro.
COPY packages/ /app/packages/
COPY shared/rest_auth.py /app/rest_auth.py
# The whole service directory, not file by file: on 2026-10-20 a new module
# (eri-brain-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. This also brings the brain_api/ package server.py is built from.
# Tests and fixtures are left out by .dockerignore.
COPY eri-brain-api/ /app/

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8050"]
