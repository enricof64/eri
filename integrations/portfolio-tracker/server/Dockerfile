# finance-agent (ERI Finance): OpenAPI tool server over Wealthfolio + the bank feed.
# Build context = repository root: docker build -f integrations/portfolio-tracker/server/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
WORKDIR /app
COPY integrations/portfolio-tracker/server/requirements.lock /app/requirements.lock
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --disable-pip-version-check --require-hashes -r /app/requirements.lock
# Only the broker verifier of brain_core (stdlib + cryptography): FINANCE_BROKER_JWKS.
COPY packages/brain_core/__init__.py /app/brain_core/__init__.py
COPY packages/brain_core/broker.py /app/brain_core/broker.py
COPY integrations/portfolio-tracker/server/finance_agent /app/finance_agent
# The tax parameter packs (public law as data): the engine reads no file, so the agent reads them here and sends them in the request (FINANCE_TAX_PACKS_DIR).
COPY tax-packs /app/tax-packs
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "finance_agent.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
