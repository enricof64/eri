# ERI Code sandbox: one container per running prompt (see code-runner/).
# Build context = repository root (like every image here):
#   docker build -f code-sandbox/Dockerfile .
# Toolchain: Python 3.14 + pytest/ruff, Node 22, git, ripgrep, fd, curl, a
# minimal C toolchain (gcc/g++/make/libc6-dev/pkg-config/libssl-dev — so
# `cargo build`/`cargo test` link and native Python/Node packages build; the
# shared Rust toolchain mounted per SPEC §135 has no linker of its own), and
# Pi pinned (engine upgrades = image rebuild + eval rerun, never in place;
# version in tools/package.json).
# OpenSpec CLI pinned (session modes Plan/Task, SPEC §25.16): the agent reads
# templates/instructions with it, the runner runs init/new/validate/archive in
# a network-less copy of this image. Telemetry off (no network anyway).
# Network is NOT a property of the image: the runner attaches it to an
# internal network whose only peer is the LLM egress proxy.
# Everything pinned (docs/dev/pinning.md): both base images by version AND
# digest, the npm tools by tools/package-lock.json (`npm ci`: transitive
# dependencies too, with integrity hashes: a `^` range inside Pi can no longer
# drift on a rebuild), the Python profile by requirements.lock (hashes).
FROM node:22.23.3-bookworm-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 AS node

FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
# Pi and the OpenSpec CLI: versions in code-sandbox/tools/package.json.
COPY code-sandbox/tools/package.json code-sandbox/tools/package-lock.json /opt/eri/tools/
RUN --mount=type=cache,target=/root/.npm ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && apt-get update \
 && apt-get install -y --no-install-recommends git ripgrep fd-find procps ca-certificates curl \
    gcc g++ make libc6-dev pkg-config libssl-dev \
 && ln -s /usr/bin/fdfind /usr/local/bin/fd \
 && rm -rf /var/lib/apt/lists/* \
 && cd /opt/eri/tools && npm ci --omit=dev --no-audit --no-fund \
 && ln -s /opt/eri/tools/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js /usr/local/bin/pi \
 && ln -s /opt/eri/tools/node_modules/@fission-ai/openspec/bin/openspec.js /usr/local/bin/openspec \
 && ln -s /opt/eri/tools/node_modules/.bin/codegraph /usr/local/bin/codegraph \
 && openspec --version
# Default Python profile: test tools + the dependencies of this repository's
# services, so their suites run offline inside the sandbox. Per-repo profiles
# (node, kotlin) are separate images later (CODE_SANDBOX_IMAGE).
# requirements.lock = code-sandbox/requirements.txt (pytest, ruff) +
# brain-assist/ and code-runner/ requirements, resolved together for 3.11.
COPY code-sandbox/requirements.lock /opt/eri/requirements.lock
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r /opt/eri/requirements.lock
# The ERI layer on Pi shared with the eri CLI (eri-pi/core, ADR 0006), from
# the same commit: Pi loads its runner entry (the policy gate, host and graph
# tools) with `-e /opt/eri/eri-pi/src/runner/gate.ts` (jiti, no build step).
COPY eri-pi/core/package.json /opt/eri/eri-pi/package.json
COPY eri-pi/core/src /opt/eri/eri-pi/src
COPY eri-pi/core/policy/platforms.json /opt/eri/eri-pi/policy/platforms.json
ENV PI_OFFLINE=1 PI_SKIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENSPEC_TELEMETRY=0 DO_NOT_TRACK=1
WORKDIR /work
