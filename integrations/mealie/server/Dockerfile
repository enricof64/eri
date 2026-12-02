# chef-agent (ERI Chef, SPEC §30): OpenAPI tool server over Mealie.
# Build context = repository root: docker build -f integrations/mealie/server/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
WORKDIR /app
COPY integrations/mealie/server/requirements.lock /app/requirements.lock
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --disable-pip-version-check --require-hashes -r /app/requirements.lock
COPY packages/brain_core/__init__.py /app/brain_core/__init__.py
COPY packages/brain_core/broker.py /app/brain_core/broker.py
COPY packages/brain_core/netguard.py /app/brain_core/netguard.py
COPY integrations/mealie/server/chef_agent /app/chef_agent
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 CHEF_DATA_DIR=/data
# Manuale di cucina (SQLite) e cache USDA/Open Food Facts: in compose va
# montato un volume su /data, altrimenti si ricostruisce dal seme a ogni avvio.
RUN mkdir -p /data && chown 65534:65534 /data
USER 65534:65534
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "chef_agent.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
