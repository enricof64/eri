# eri-finance-engine: the numeric engine of ERI Finance (performance and Monte Carlo), pure compute.
# Build context = repository root:
#   docker build -f rust/bins/eri-finance-engine-server/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md), the same as eri-docker-proxy.
# The binary is static (musl) and is the only file of the final image: no shell,
# no libc, no interpreter. NOT deployed by this change: documentation and files only.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
# the whole workspace (cargo reads every member's manifest) and the vendored crates it references
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/rust/target \
    cd rust \
 && cargo build --locked --release -p eri-finance-engine-server \
 && install -D -m 0755 target/release/eri-finance-engine /out/eri-finance-engine

FROM scratch
COPY --from=build /out/eri-finance-engine /eri-finance-engine
# Not root. No volume, no secret, no file is ever read or written: run it with
# read_only: true, cap_drop: [ALL], no-new-privileges, and no network except the
# loopback it shares with its caller (docs/dev/eri-finance-engine.md, section 9).
USER 10001:10001
ENV FINANCE_ENGINE_LISTEN=127.0.0.1:8799
HEALTHCHECK --interval=30s --timeout=3s --start-period=3s --retries=3 CMD ["/eri-finance-engine", "--health"]
ENTRYPOINT ["/eri-finance-engine"]
CMD ["serve"]
