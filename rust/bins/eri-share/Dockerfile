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
# The two mount points, with the owner the gateway runs as: a NEW named volume takes the owner and mode of the image's directory, so
# /state is writable for the gateway (and for nobody else) from the first start; /bundles is a mount point only, owned by root, 0555.
RUN install -d -m 0750 -o 10002 -g 10003 /out/state \
 && install -d -m 0555 -o 0 -g 0 /out/bundles

FROM scratch
COPY --from=build /out/eri-share /eri-share
COPY --from=build --chown=10002:10003 /out/state /state
COPY --from=build /out/bundles /bundles
# Not root, and not the Files server's uid: the bundle area is group-readable for this uid only (docs/operate/share-gateway.md).
USER 10002:10003
# Nothing but the binary and two empty directories: no shell, no package manager, no libc, no CA store (the gateway opens no connection).
# Run it the way docs/operate/share-gateway.md says: read_only, cap_drop ALL, no-new-privileges, a read-only /bundles. Its own start-up
# self-check (ERI_SHARE_SELF_CHECK, docs/dev/public-exposure.md) refuses to start as root, on a writable /bundles, with a Docker socket
# visible or with another service's credentials in the environment.
LABEL org.opencontainers.image.title="eri-share" \
      org.opencontainers.image.description="ERI Share public gateway: serves published bundles from a read-only copy" \
      org.opencontainers.image.licenses="MPL-2.0"
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD ["/eri-share", "health"]
ENTRYPOINT ["/eri-share"]
CMD ["serve"]
