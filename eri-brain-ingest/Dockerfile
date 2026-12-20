# Contesto di build: la RADICE del repository.
#   docker build -f eri-brain-ingest/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl libreoffice ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Requirements prima del codice: qui il layer di pip vale minuti (libreoffice e
# ffmpeg sono già installati sopra, ma le ruote Python non sono gratis).
COPY eri-brain-ingest/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

# Optional copyleft extras, OFF in the published image: nothing in it is
# (A)GPL. An operator who wants them builds their own image:
#   docker build -f eri-brain-ingest/Dockerfile --build-arg INGEST_EXTRAS="pymupdf==1.28.2 extract-msg==0.56.1" .
# (pin them: an unpinned extra floats like any other `pip install x`.)
# and turns them on with PDF_TEXT_ENGINE=pymupdf / MSG_ENGINE=extract-msg.
# That image is then AGPL-3.0 (pymupdf) / GPL-3.0 (extract-msg) as a whole:
# THIRD_PARTY_NOTICES.md §2.1. Not needed: docs/benchmarks/pdf-epub-msg.md.
ARG INGEST_EXTRAS=""
RUN if [ -n "$INGEST_EXTRAS" ]; then pip install --no-cache-dir $INGEST_EXTRAS; fi

# ingest.py fa sys.path.insert(0, "/app/packages").
COPY packages/ /app/packages/
# scripts/ non è importato da ingest.py: serve a
# `docker exec eri-brain-ingest python scripts/…` (backfill, riconciliazione). Senza
# questa riga quell'uso operativo sparisce, e ce ne si accorge nel momento del
# bisogno. 19 file, meno di 600 KB.
COPY scripts/ /app/scripts/
# The whole service directory, not file by file: on 2026-10-20 a new module
# (eri-brain-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. Tests and fixtures are left out by .dockerignore.
COPY eri-brain-ingest/ /app/

# glibc gives every thread that allocates its own malloc arena (asyncio.to_thread, httpx): with the default
# (8 x cores) the freed heap of a cycle stays spread over many arenas that are never trimmed, and goes to swap.
# Two arenas are plenty for one event loop and a few worker threads.
ENV MALLOC_ARENA_MAX=2

# Liveness, non "il ciclo notturno e' girato": ingest.py tocca /tmp/ingest-alive
# ogni minuto finche' lo scheduler gira e il worker della coda e' vivo (vedi
# LIVENESS_FILE in ingest.py). Un healthcheck sull'heartbeat del ciclo notturno
# sbaglia: un deploy pochi minuti dopo l'orario del ciclo lo fa saltare, e il
# container resta `unhealthy` per ore con il servizio funzionante. Il ciclo notturno lo sorveglia
# il ping di Healthchecks (HC_PING_URL), piu' un WARNING orario nei log.
# 10 minuti: un ciclo che tiene occupato l'event loop per qualche secondo non
# deve bastare a far scattare il rosso.
HEALTHCHECK --interval=1m --timeout=5s --start-period=2m --retries=3 \
  CMD [ -n "$(find /tmp/ingest-alive -mmin -10 2>/dev/null)" ] || exit 1

CMD ["python", "ingest.py"]
