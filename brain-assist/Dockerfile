# Contesto di build: la RADICE del repository.
#   docker build -f brain-assist/Dockerfile .
# Nessuna dipendenza da shared/ o packages/: brain-assist parla con eri-brain-api
# solo via HTTP (SPEC: "il Second Brain e' l'harness", niente import diretti).
# Unica eccezione, un file di sole regole (stdlib): le impostazioni d'istanza,
# packages/brain_core/instance.py, copiato sotto /app/brain_core/.

# ── himalaya (P9 posta) ─────────────────────────────────────────────────────
# Binario statico (musl) della release ufficiale, versione FISSATA e
# verificata con sha256 (archivio E binario). 1.2.0 e' la stessa del vecchio
# harness (sha256 identico): la sua config TOML funziona cosi' com'e'. Aggiornare = cambiare i cinque ARG insieme.
# Due architetture (#377, immagini arm64 per Apple Silicon e Raspberry):
# si scaricano entrambi gli archivi e si tiene quello di TARGETARCH, così
# ogni checksum resta un ARG fisso. `--version` alla fine esegue il binario
# scelto: un binario dell'architettura sbagliata fa fallire la build qui,
# non il primo strumento della posta in produzione.
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170 AS himalaya
ARG TARGETARCH
ARG HIMALAYA_VERSION=1.2.0
ARG HIMALAYA_TGZ_SHA256_AMD64=e04e6382e3e664ef34b01afa1a2216113194a2975d2859727647b22d9b36d4e4
ARG HIMALAYA_BIN_SHA256_AMD64=9529d2584add1c4343f32524e6f985e7c98d491f3b854747318020eb1ec1df7f
ARG HIMALAYA_TGZ_SHA256_ARM64=643020b220991fac67726f3be11310fcf806e757feadbbab3efbddd713597872
ARG HIMALAYA_BIN_SHA256_ARM64=05d6ad667f0eab509468562a53c5d8253d3a2fe29b9176d9f3fc9a5888dba748
ADD https://github.com/pimalaya/himalaya/releases/download/v${HIMALAYA_VERSION}/himalaya.x86_64-linux.tgz /tmp/himalaya-amd64.tgz
ADD https://github.com/pimalaya/himalaya/releases/download/v${HIMALAYA_VERSION}/himalaya.aarch64-linux.tgz /tmp/himalaya-arm64.tgz
RUN set -e; \
    case "${TARGETARCH:-amd64}" in \
      amd64) tgz_sha="${HIMALAYA_TGZ_SHA256_AMD64}"; bin_sha="${HIMALAYA_BIN_SHA256_AMD64}" ;; \
      arm64) tgz_sha="${HIMALAYA_TGZ_SHA256_ARM64}"; bin_sha="${HIMALAYA_BIN_SHA256_ARM64}" ;; \
      *) echo "himalaya: architettura non supportata: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    tgz="/tmp/himalaya-${TARGETARCH:-amd64}.tgz"; \
    echo "${tgz_sha}  ${tgz}" | sha256sum -c -; \
    tar -xzf "${tgz}" -C /tmp himalaya; \
    echo "${bin_sha}  /tmp/himalaya" | sha256sum -c -; \
    chmod 0755 /tmp/himalaya; \
    /tmp/himalaya --version

FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

# Solo il binario (~28 MB), niente man/completamenti. Config montata in sola
# lettura su /config/himalaya (MAIL_HIMALAYA_CONFIG): senza, gli strumenti
# della posta non si registrano.
COPY --from=himalaya /tmp/himalaya /usr/local/bin/himalaya

# ── ssh (P9 ops) ────────────────────────────────────────────────────────────
# Solo il CLIENT: `stato_server` chiede al broker hermes-ops sull'host i verbi
# di sola lettura, con una chiave dedicata montata ro su /config/ssh
# (OPS_SSH_KEY). Senza chiave lo strumento non si registra.
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-client \
 && rm -rf /var/lib/apt/lists/*

COPY brain-assist/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

COPY brain-assist/assist /app/assist
COPY packages/brain_core/instance.py packages/brain_core/assistant_name.py packages/brain_core/netguard.py packages/brain_core/dav.py packages/brain_core/crm_facts.py packages/brain_core/retention.py packages/brain_core/rawpaths.py /app/brain_core/
# Agent Studio «Preset» shelf (SPEC §17.7): the packaged agents, one JSON
# format with the agents people export. /app/presets is the default
# AGENT_PRESETS_DIR (assist/agents/studio.py).
COPY brain-assist/presets /app/presets
COPY integrations/mealie/agent/eri-chef.json integrations/portfolio-tracker/agent/eri-finance.json integrations/open-wearables/agent/eri-health.json /app/presets/
# The signed actor (TASKS_BACKEND=pim: the Brain proves to eri-pim whom it acts for). Stdlib only; `brain_core/auth/` has no
# `__init__` here, like `brain_core/` itself (namespace packages).
COPY packages/brain_core/auth/actorsig.py /app/brain_core/auth/actorsig.py
# The model-role resolver (SPEC 826.6): its own line, so the COPY line above stays free for the other brain_core files.
COPY packages/brain_core/model_roles.py /app/brain_core/
# Old env names still read for one release (SPEC 947.2.1): stdlib only.
COPY packages/brain_core/compat_env.py /app/brain_core/
# The list of background jobs (SPEC 840): the catalogue shared with eri-brain-api and eri-brain-ingest; stdlib only.
COPY packages/brain_core/job_models.py /app/brain_core/
# The one reading of a completion's answer (never the thought): stdlib only.
COPY packages/brain_core/llm_text.py /app/brain_core/
# Prometheus text rendering for /metrics (reliability audit); stdlib only.
COPY packages/brain_core/prom.py /app/brain_core/
# The single reader of a model reply (audit Q4-1: the answer is `content`, never the thought); stdlib only.
COPY packages/brain_core/llm_guard.py /app/brain_core/
# ERI_CATEGORIES (one category list), ERI_MODULES (module table) and the add-on manifest reader
COPY packages/brain_core/categories.py packages/brain_core/modules.py packages/brain_core/addons.py /app/brain_core/
# The versioned runner for the per-feature SQLite files (user_version); stdlib only.
COPY packages/brain_core/sqlite_migrate.py /app/brain_core/
# The short-lived ERI Files session token: the reference verifier shared with the Files server tests (POST /v1/files/session); stdlib only.
COPY packages/brain_core/files_session.py /app/brain_core/
# The file layer (FileStore, WebDAV/Nextcloud/local adapters; stdlib + httpx + netguard): a whole package, not a file.
COPY packages/brain_core/files/ /app/brain_core/files/

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# UN solo worker: le sessioni stanno in memoria del processo (vedi
# assist/orchestrator.py). Con due worker una action_result potrebbe arrivare
# al processo che non conosce la sessione.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3).status==200 else 1)"
# `assist.serve` is `uvicorn assist.main:app --workers 1 --proxy-headers` plus a
# SIGTERM hook and --timeout-graceful-shutdown (SPEC §217): with an open SSE
# stream the plain CLI never reached the lifespan shutdown (no turn drain) and
# Docker killed it. Every wait of the shutdown is capped by one deadline,
# STOP_GRACE_S (45) minus an 8 s cleanup margin, counted from SIGTERM
# (docs/deploy/graceful-restart.md).
CMD ["python", "-m", "assist.serve"]
