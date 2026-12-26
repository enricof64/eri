# eri-files: the ERI Files server (documents archive, WebDAV bridge, sync API). Trust level T4': it parses the
# files of users, so it is its own image, with no database credentials and no Docker socket (docs/dev/rust.md).
# Build context = repository root:
#   docker build -f rust/bins/eri-files-server/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md), the same one as eri-docker-proxy. The binary is
# static (musl) and is the only file of the final image. `third-party/` holds the vendored WebDAV engine
# (third-party/dav-server/PATCHES.md): it is outside `rust/` and MUST be copied too.
FROM rust:1.100.0-alpine@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS build
WORKDIR /src
RUN apk add --no-cache musl-dev
COPY rust/ rust/
COPY third-party/ third-party/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/src/rust/target,sharing=locked \
    cd rust \
 && cargo build --locked --release -p eri-files-server \
 && install -D -m 0755 target/release/eri-files /out/eri-files

FROM scratch
COPY --from=build /out/eri-files /eri-files
# Not root. The volume (ERI_FILES_VOLUMES) is a direct disk path owned by this uid, never a `/mnt/user` FUSE path:
# the server refuses to start where `renameat2(RENAME_NOREPLACE)` does not work.
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD ["/eri-files", "health"]
ENTRYPOINT ["/eri-files"]
CMD ["serve"]
