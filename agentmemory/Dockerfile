# Context: the repository ROOT.
#   docker build -f agentmemory/Dockerfile .
#
# agentmemory (https://github.com/rohitg00/agentmemory) = iii engine + a Node
# worker that registers the /agentmemory/* functions on it. Both run in this
# one container, started by the upstream `agentmemory` CLI (same recipe as
# upstream deploy/coolify), as the unprivileged uid 65532.
#
# Versions are PINNED. Never install @agentmemory/agentmemory unversioned: on
# 2026-10-11 a rebuild silently picked up 0.9.30, whose engine config no longer
# launches the worker (iii-exec), and the next recreate (2026-10-14) left the
# engine running with no worker: every /agentmemory/* route 404.
# The worker speaks the wire protocol of the engine it was built against, so
# III_VERSION and III_SDK_VERSION must move together (check the iii-sdk
# dependency of the new agentmemory release); the build refuses a mismatch.
# The three iii numbers below (engine image, in-stage III_VERSION,
# III_SDK_VERSION) are the same release; renovate.json does not bump the
# engine on its own (only its digest), it moves with AGENTMEMORY_VERSION.
ARG III_VERSION=0.22.1@sha256:bbb992c0e915f6ec3e4bcd81f7fc2cbff2c81688a282a850587b59e9bdb5a656
FROM iiidev/iii:${III_VERSION} AS iii-base

FROM node:22-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392

ARG AGENTMEMORY_VERSION=0.9.30
ARG III_VERSION=0.22.1
ARG III_SDK_VERSION=0.22.1

RUN apt-get update \
 && apt-get install -y --no-install-recommends tini ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=iii-base /app/iii /usr/local/bin/iii
RUN iii --version 2>&1 | grep -qF "${III_VERSION}" \
 || { echo "iiidev/iii:${III_VERSION} does not contain iii ${III_VERSION}" >&2; exit 1; }

WORKDIR /opt/agentmemory
RUN [ "${III_VERSION}" = "${III_SDK_VERSION}" ] \
 || { echo "III_VERSION and III_SDK_VERSION must be the same release" >&2; exit 1; }
RUN printf '{"name":"agentmemory-deploy","version":"1.0.0","private":true,"overrides":{"iii-sdk":"%s"}}\n' "${III_SDK_VERSION}" > package.json \
 && npm install "@agentmemory/agentmemory@${AGENTMEMORY_VERSION}" --omit=optional --no-fund --no-audit \
 && npm cache clean --force \
 && node -e "const v=require('@agentmemory/agentmemory/package.json').version;if(v!=='${AGENTMEMORY_VERSION}'){console.error('installed '+v);process.exit(1)}" \
 && ln -s /opt/agentmemory/node_modules/.bin/agentmemory /usr/local/bin/agentmemory

# The engine runs with the config's directory as cwd and seeds ./config/
# there on boot: that directory must be writable by the runtime user. It is
# container-local on purpose (a recreate re-seeds from iii-config.yaml; the
# CLI also clears stale seeds on every start).
COPY agentmemory/iii-config.yaml /opt/agentmemory/engine/iii-config.yaml
COPY --chmod=0755 agentmemory/entrypoint.sh /usr/local/bin/agentmemory-entrypoint.sh

RUN groupadd -g 65532 nonroot && useradd -u 65532 -g nonroot -d /home/nonroot -m nonroot \
 && mkdir -p /data && chown 65532:65532 /data /opt/agentmemory/engine

ENV AGENTMEMORY_DATA_DIR=/data \
    AGENTMEMORY_III_CONFIG=/opt/agentmemory/engine/iii-config.yaml \
    AGENTMEMORY_III_VERSION=${III_VERSION} \
    III_TELEMETRY_ENABLED=false \
    MALLOC_ARENA_MAX=2 \
    TINI_SUBREAPER=1

USER 65532
WORKDIR /data
EXPOSE 3111 3112
VOLUME ["/data"]
# /agentmemory/livez is served by the WORKER (no auth): it is 404 when the
# engine runs without it, which is exactly the 2026-10-14 failure.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3111/agentmemory/livez').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/agentmemory-entrypoint.sh"]
