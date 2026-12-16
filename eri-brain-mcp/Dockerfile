# Contesto di build: la RADICE del repository.
#   docker build -f eri-brain-mcp/Dockerfile .
# server.py importa brain_auth e brain_oauth, che stanno in shared/.
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

COPY eri-brain-mcp/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

COPY shared/brain_auth.py /app/brain_auth.py
COPY shared/brain_oauth.py /app/brain_oauth.py
COPY shared/compat_env.py /app/compat_env.py
# The whole service directory, not file by file: on 2026-10-20 a new module
# (eri-brain-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. Tests and fixtures are left out by .dockerignore.
COPY eri-brain-mcp/ /app/

# Not root (security audit 2026-12-04): this service keeps no state and mounts nothing writable, so it needs
# no privilege. The user has no login shell and no home worth keeping.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin eri
ENV HOME=/tmp
USER 10001:10001

CMD ["python", "server.py"]
