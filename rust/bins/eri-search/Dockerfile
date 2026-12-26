# eri-search: the web-search gateway (SearXNG-compatible API, provider chain, caps, cache). Build context = repository root:
#   docker build -f rust/bins/eri-search/Dockerfile .
# Same pinned base as the other Rust images (docs/dev/pinning.md). The binary is static (musl) and is the only file of the final
# image: no shell, no package manager. TLS roots are compiled in, so there is no CA store either.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-search \
 && install -D -m 0755 target/release/eri-search /out/eri-search
# /data holds the service's own SQLite file and the settings saved from the admin API: a NEW named volume takes the owner and mode
# of this directory, so it is writable for the service (and nobody else) from the first start.
RUN install -d -m 0750 -o 10005 -g 10005 /out/data

FROM scratch
COPY --from=build /out/eri-search /eri-search
COPY --from=build --chown=10005:10005 /out/data /data
USER 10005:10005
# The config file is mounted at /etc/eri-search/config.toml (docker-compose.yml, profile `search-gateway`). Keys come from the
# environment only (docs/operate/eri-search.md).
ENV ERI_SEARCH_CONFIG=/etc/eri-search/config.toml
LABEL org.opencontainers.image.title="eri-search" \
      org.opencontainers.image.description="ERI Search: web-search gateway with provider chain, caps and cache" \
      org.opencontainers.image.licenses="MPL-2.0"
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["/eri-search", "health"]
ENTRYPOINT ["/eri-search"]
CMD ["serve"]
