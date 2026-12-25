# eri-mail: the ERI Mail core service (read store, search, sender pins, outbox and sending). Trust level T3: it holds the key of
# the mail store, so it is its own image, with no database credentials and no Docker socket (docs/dev/eri-mail.md).
# Build context = repository root:
#   docker build -f rust/bins/eri-mail/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md), the same one as eri-files. The binary is static (musl) and is the
# only file of the final image; TLS roots for SMTP are compiled in (webpki), so no CA bundle is needed. `third-party/` holds
# vendored crates of the workspace and MUST be copied too (cargo reads every member's manifest).
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-mail-server \
 && install -D -m 0755 target/release/eri-mail /out/eri-mail

FROM scratch
COPY --from=build /out/eri-mail /eri-mail
# Not root. The store directory (read side) and the outbox directory are mounted by the operator and must be readable (store) and
# writable (outbox) by this uid; the key files are mounted read-only, mode 0600 for this uid.
USER 10001:10001
# `eri-mail health` GETs /health on ERI_MAIL_LISTEN: the image has no shell and no curl.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["/eri-mail", "health"]
ENTRYPOINT ["/eri-mail"]
CMD ["serve"]
