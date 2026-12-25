# Throwaway image for scripts/smoke-files-share-search.sh: the three binaries built from THIS checkout, in one cargo
# invocation (one dependency build), run as separate containers with another entrypoint. Never published, never pulled.
# Same pinned base as rust/bins/eri-files-server/Dockerfile. Build context = repository root.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-files-server -p eri-share -p eri-search \
 && install -D -m 0755 target/release/eri-files /out/eri-files \
 && install -D -m 0755 target/release/eri-share /out/eri-share \
 && install -D -m 0755 target/release/eri-search /out/eri-search
FROM scratch
COPY --from=build /out/eri-files /eri-files
COPY --from=build /out/eri-share /eri-share
COPY --from=build /out/eri-search /eri-search
