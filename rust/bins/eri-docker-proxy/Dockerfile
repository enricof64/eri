# eri-docker-proxy: the restrictive Docker Engine API proxy, in Rust (trust level T0).
# Same configuration and decisions as code-docker-proxy (Python), which keeps
# being built for one release as the rollback (DEVIATIONS.md, docs/dev/rust.md).
# Build context = repository root:
#   docker build -f rust/bins/eri-docker-proxy/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md). The binary is
# static (musl) and is the only file of the final image: no shell, no libc, no
# interpreter next to the Docker socket.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
# the whole workspace (cargo reads every member's manifest) and the platform
# profiles compiled into the binary (src/platform.rs)
COPY rust/ rust/
COPY third-party/ third-party/
COPY apps/eri-cli/core/policy/platforms.json apps/eri-cli/core/policy/platforms.json
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-docker-proxy \
 && install -D -m 0755 target/release/eri-docker-proxy /out/eri-docker-proxy \
 && mkdir -p /out/run/docker-proxy

FROM scratch
COPY --from=build /out/eri-docker-proxy /eri-docker-proxy
# The socket directory: a fresh named volume mounted here inherits this owner,
# so the unprivileged user can create the socket in it.
COPY --from=build --chown=10001:10001 /out/run/docker-proxy /run/docker-proxy
# Not root. To reach the host Docker socket (root:docker 0660) the compose
# block adds the host's docker group (group_add); see DEVIATIONS.md, "User".
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["/eri-docker-proxy", "--health"]
ENTRYPOINT ["/eri-docker-proxy"]
