# Contesto di build: la RADICE del repository.
#   docker build -f noop-bridge/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app
COPY noop-bridge/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock
COPY noop-bridge/noop_bridge /app/noop_bridge
COPY shared/compat_env.py /app/compat_env.py
# Stesso UID di noop_sync (10001): il database del ricevitore è in WAL e anche
# un lettore deve poter aprire il file -shm accanto. Il ponte lo apre comunque
# in sola lettura (mode=ro, PRAGMA query_only).
RUN useradd -u 10001 -M -s /usr/sbin/nologin noop && mkdir -p /state && chown 10001:10001 /state
USER 10001
ENV PYTHONUNBUFFERED=1
# Sano se l'ultimo giro è finito da meno di 3 intervalli (default 15 min).
HEALTHCHECK --interval=5m --timeout=5s --start-period=10m --retries=2 \
  CMD python -c "import os,time,sys; i=int(os.getenv('NOOP_BRIDGE_INTERVAL_MIN','15') or 15); p=os.getenv('NOOP_BRIDGE_HEARTBEAT','/state/heartbeat'); sys.exit(0 if time.time()-int(open(p).read())<3*i*60+300 else 1)"
CMD ["python", "-m", "noop_bridge"]
