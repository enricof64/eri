# Contesto di build: la RADICE del repository.
#   docker build -f agentmemory-gateway/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app
COPY agentmemory-gateway/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock
# The whole service directory, not file by file: on 2026-10-20 a new module
# (mem0-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. Tests and fixtures are left out by .dockerignore.
COPY agentmemory-gateway/ /app/
RUN useradd -u 65532 -M -s /usr/sbin/nologin nonroot
USER 65532
EXPOSE 3110
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3110/healthz', timeout=4)"
CMD ["uvicorn", "gateway:app", "--host", "0.0.0.0", "--port", "3110", "--proxy-headers"]
