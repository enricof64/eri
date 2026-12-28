# eri-pim: the ERI PIM service (contacts and calendars: the single writer of schema `pim`, the /v1/crm and /v1/calendar routes, the
# CardDAV/CalDAV listener, the plain-file mirror). Build context = repository root:
#   docker build -f rust/bins/eri-pim/Dockerfile .
# Same pinned base as the other Rust images (docs/dev/pinning.md). Both binaries are static (musl); the final image holds only them
# and an empty /data: no shell, no package manager, no CA store (the service opens no TLS connection: the database is on the compose
# network and the sync runner talks plain HTTP to eri-pim and to the Brain API; remotes behind TLS go through ERI_PIM_SYNC_CA_FILE).
# The image carries two programs: `eri-pim` (the default) and `eri-pim-sync-run` (the optional external-calendar sync runner, started
# only by the profile `pim-sync` with `entrypoint: ["/eri-pim-sync-run"]`, docs/operate/pim-calendar-sync.md) and a third,
# `eri-import-fetch` (the read-only fetcher of the migration, run once with `--entrypoint /eri-import-fetch`, docs/operate/pim-migration.md).
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-pim-server -p eri-pim-sync-run -p eri-import-fetch \
 && install -D -m 0755 target/release/eri-pim /out/eri-pim \
 && install -D -m 0755 target/release/eri-pim-sync-run /out/eri-pim-sync-run \
 && install -D -m 0755 target/release/eri-import-fetch /out/eri-import-fetch
# /data holds the plain-file mirror (ERI_PIM_EXPORT_DIR=/data/export) and nothing else: a NEW named volume takes the owner and mode of
# this directory, so it is writable for the service (and nobody else) from the first start.
RUN install -d -m 0750 -o 10006 -g 10006 /out/data

FROM scratch
COPY --from=build /out/eri-pim /eri-pim
COPY --from=build /out/eri-pim-sync-run /eri-pim-sync-run
COPY --from=build /out/eri-import-fetch /eri-import-fetch
COPY --from=build --chown=10006:10006 /out/data /data
USER 10006:10006
# Listeners default to loopback in the binary; the compose file sets 0.0.0.0:8800 (API) and 0.0.0.0:8801 (DAV). The database URL and
# the actor secret come from files (ERI_PIM_DATABASE_URL_FILE, ERI_PIM_ACTOR_SECRET_FILE): never baked into the image.
LABEL org.opencontainers.image.title="eri-pim" \
      org.opencontainers.image.description="ERI PIM: native contacts and calendars (single writer of schema pim, CardDAV/CalDAV, plain-file mirror)" \
      org.opencontainers.image.licenses="MPL-2.0"
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD ["/eri-pim", "health"]
ENTRYPOINT ["/eri-pim"]
CMD ["serve"]
