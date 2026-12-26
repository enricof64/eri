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
# libncurses6/libxml2/libedit2/zlib1g-dev (~40 MB, mostly libicu72 via libxml2) are the runtime
# libraries of the Swift toolchain mounted from the shared cache (libcurl4, libsqlite3, libstdc++,
# libgcc-dev, binutils, tzdata are already here); no lldb, so no libpython.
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
    libncurses6 libxml2 libedit2 zlib1g-dev \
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
# The ERI layer on Pi shared with the eri CLI (apps/eri-cli/core, ADR 0006), from
# the same commit: Pi loads its runner entry (the policy gate, host and graph
# tools) with `-e /opt/eri/eri-pi/src/runner/gate.ts` (jiti, no build step).
COPY apps/eri-cli/core/package.json /opt/eri/eri-pi/package.json
COPY apps/eri-cli/core/src /opt/eri/eri-pi/src
COPY apps/eri-cli/core/policy/platforms.json /opt/eri/eri-pi/policy/platforms.json
# The advisor tool of Pi (vendored pi-advisor, MIT): loaded with `-e` in every run; its tool is allowlisted only when the
# session's person turned the advisor on (SPEC §193), otherwise it only offers it after repeated failures (SPEC §203); jiti, no build step.
COPY code-sandbox/pi-advisor /opt/eri/pi-advisor
# Code maps (SPEC §181): Floorplan's skill folder at a pinned commit for the
# runner's `maps` jobs (code_runner/maps.py FLOORPLAN_COMMIT must match; a test
# checks it). Its own CHECKSUMS.txt is verified file by file, and that file's
# hash is pinned here, so neither a moved tag nor a changed file goes through.
# Never fetched at run time. MIT; it bundles elkjs (EPL-2.0) and fonts (OFL)
# into every map: THIRD_PARTY_NOTICES.md.
ARG FLOORPLAN_COMMIT=70be3f40f9c2e061290b76027f180d9ff892edd6
ARG FLOORPLAN_CHECKSUMS_SHA256=92b147aac5e6d254396699802242b2cff302a6fe1da722ac1d6a695136137da5
RUN git init --quiet /tmp/floorplan && cd /tmp/floorplan \
 && git fetch --quiet --depth 1 https://github.com/haydenschmitty/floorplan.git "$FLOORPLAN_COMMIT" \
 && git -c advice.detachedHead=false checkout --quiet FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$FLOORPLAN_COMMIT" \
 && echo "$FLOORPLAN_CHECKSUMS_SHA256  CHECKSUMS.txt" | sha256sum -c --quiet \
 && grep -v '^#' CHECKSUMS.txt | sha256sum -c --quiet \
 && mkdir -p /opt/eri/maps && cp -r skills/floorplan /opt/eri/maps/floorplan \
 && cp LICENSE /opt/eri/maps/floorplan/LICENSE \
 && cd / && rm -rf /tmp/floorplan
# Archify (SPEC §181.17): the skill folder of release 3.2.0 at a pinned commit
# for the diagrams on demand (code_runner/maps_archify.py ARCHIFY_COMMIT must
# match; a test checks it). It ships no CHECKSUMS file, so the SHA-256 of its
# whole folder (every file's hash, sorted by path) is pinned here as well.
# No Chromium: the runner skips `finalize`'s browser gate and says so in the
# receipt (owner decision 5). Never fetched at run time; its update check is
# off in every run (ARCHIFY_UPDATE_CHECK_DISABLED=1). MIT at this commit;
# it inlines JetBrains Mono (OFL-1.1): THIRD_PARTY_NOTICES.md.
ARG ARCHIFY_COMMIT=208acba8d412335185b2056fedf54b3405df43fb
ARG ARCHIFY_TREE_SHA256=7f662ac98008b0d243c72191dab8004d131b498cd505d2f5d63185f4da2a13e6
RUN git init --quiet /tmp/archify && cd /tmp/archify \
 && git fetch --quiet --depth 1 https://github.com/tt-a1i/archify.git "$ARCHIFY_COMMIT" \
 && git -c advice.detachedHead=false checkout --quiet FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$ARCHIFY_COMMIT" \
 && test "$(find archify -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)" \
      = "$ARCHIFY_TREE_SHA256" \
 && cp -r archify /opt/eri/maps/archify \
 && cd / && rm -rf /tmp/archify
ENV PI_OFFLINE=1 PI_SKIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENSPEC_TELEMETRY=0 DO_NOT_TRACK=1 ARCHIFY_UPDATE_CHECK_DISABLED=1
WORKDIR /work
