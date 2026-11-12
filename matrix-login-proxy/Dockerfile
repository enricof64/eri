# matrix-login-proxy: the ONLY service that touches mautrix-whatsapp's own
# Postgres directly (a dedicated read-only role, sql/readonly-role.sql).
# Build context = repository root: docker build -f matrix-login-proxy/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
WORKDIR /app
COPY matrix-login-proxy/requirements.lock /app/requirements.lock
RUN --mount=type=cache,target=/root/.cache/pip pip install --disable-pip-version-check --require-hashes -r /app/requirements.lock
COPY matrix-login-proxy/login_proxy /app/login_proxy
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "login_proxy.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
