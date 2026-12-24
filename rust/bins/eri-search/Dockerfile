# eri-search: the web-search gateway (a SearXNG-compatible endpoint that manages the free tiers of several providers).
# Build context = repository root:
#   docker build -f rust/bins/eri-search/Dockerfile .
# Same pinned base as eri-share and eri-files. The binary is static (musl, rustls, bundled SQLite) and is the only program of the
# final image: no shell, no libc, no CA store (the Mozilla roots are compiled in).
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
# The state directory, owned by the uid the service runs as: a NEW named volume takes the owner and mode of the image's directory.
RUN install -d -m 0750 -o 10004 -g 10004 /out/data \
 && install -D -m 0644 rust/bins/eri-search/config.default.toml /out/etc/eri-search/config.toml

FROM scratch
COPY --from=build /out/eri-search /eri-search
COPY --from=build --chown=10004:10004 /out/data /data
COPY --from=build /out/etc/eri-search/config.toml /etc/eri-search/config.toml
USER 10004:10004
LABEL org.opencontainers.image.title="eri-search" \
      org.opencontainers.image.description="ERI Search: a web-search gateway with a SearXNG-compatible endpoint" \
      org.opencontainers.image.licenses="MPL-2.0"
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["/eri-search", "health"]
ENTRYPOINT ["/eri-search"]
CMD ["serve"]
