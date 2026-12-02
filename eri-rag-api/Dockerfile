# Contesto di build: la RADICE del repository.
#   docker build -f eri-rag-api/Dockerfile .
# server.py importa rest_auth, che sta in shared/.
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

COPY eri-rag-api/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

# brain_core: lo stesso risolutore dell'attore di mem0-api (identità OIDC,
# token MCP con scope, token di servizio). server.py lo cerca in /app/packages.
COPY packages/ /app/packages/
COPY shared/rest_auth.py /app/rest_auth.py
# The whole service directory, not file by file: on 2026-10-20 a new module
# (mem0-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. Tests and fixtures are left out by .dockerignore.
COPY eri-rag-api/ /app/

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8771"]
