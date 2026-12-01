# health-agent (ERI Health): OpenAPI tool server — wearables, labs, medicines,
# health knowledge base, symptom triage.
# Build context = repository root: docker build -f integrations/open-wearables/server/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
WORKDIR /app
COPY integrations/open-wearables/server/requirements.lock /app/requirements.lock
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --disable-pip-version-check --require-hashes -r /app/requirements.lock
# Only the broker verifier of brain_core (stdlib + cryptography): HEALTH_BROKER_JWKS.
COPY packages/brain_core/__init__.py /app/brain_core/__init__.py
COPY packages/brain_core/broker.py /app/brain_core/broker.py
COPY integrations/open-wearables/server/health_agent /app/health_agent
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HEALTH_DATA_DIR=/data
# UID 10001 = noop_sync's: the NOOP database is in WAL mode and even a
# read-only reader must open its -shm file (same as noop-bridge).
RUN mkdir -p /data && chown 10001:10001 /data && chmod 700 /data
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
# --no-access-log: symptoms and analyte names travel in query strings.
CMD ["uvicorn", "health_agent.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header", "--no-access-log"]
