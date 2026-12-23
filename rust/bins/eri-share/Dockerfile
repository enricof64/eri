# eri-share: the public gateway of ERI Share (trust level T6: public). It serves published bundles from a READ-ONLY copy, holds no
# credential of any other service and opens no connection. Build context = repository root:
#   docker build -f rust/bins/eri-share/Dockerfile .
# Same pinned base as eri-files. The binary is static (musl) and is the only file of the final image.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-share \
 && install -D -m 0755 target/release/eri-share /out/eri-share

FROM scratch
COPY --from=build /out/eri-share /eri-share
# Not root, and not the Files server's uid: the bundle area is group-readable for this uid only (docs/operate/share-gateway.md).
USER 10002:10003
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["/eri-share", "health"]
ENTRYPOINT ["/eri-share"]
CMD ["serve"]
