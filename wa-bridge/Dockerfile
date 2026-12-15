# wa-bridge: dispositivo associato WhatsApp di ERI (whatsmeow, Go).
# Contesto di build: la RADICE del repository, come gli altri servizi
#   docker build -f wa-bridge/Dockerfile .
# Le dipendenze sono bloccate da go.sum nell'immagine: niente install a
# runtime (la lezione del vecchio harness: un `npm install` cancellava la patch a mano
# su Baileys).
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM golang:1.27.2-alpine3.24@sha256:f92b6ef800e499660581efdabdf25d9d817a9d124eaf900924f0504e7e27e12d AS build
WORKDIR /src
COPY wa-bridge/go.mod wa-bridge/go.sum ./
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY wa-bridge/*.go ./
ARG VERSION=dev
# CGO_ENABLED=0: sqlite in Go puro (modernc.org/sqlite), binario statico.
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.version=${VERSION}" -o /wa-bridge .

FROM alpine:3.24.2@sha256:294b683cb724975bec92580e1e685676bd4b50bda910ddb8c51d4cabeaec77e6
# ffmpeg: la TTS restituisce WAV, le note vocali di WhatsApp vogliono Ogg/Opus.
RUN apk add --no-cache ffmpeg ca-certificates tzdata \
 && adduser -D -u 10001 wa && mkdir -p /data && chown wa /data
COPY --from=build /wa-bridge /usr/local/bin/wa-bridge
# The binary links go.mau.fi/libsignal (GPL-3.0): the image is distributed as a
# whole under GPL-3.0 (NOTICE, THIRD_PARTY_NOTICES.md section 2.1). The Go
# sources in wa-bridge/ are MPL-2.0, which allows this (MPL-2.0 section 3.3).
# images-build.sh keeps this label instead of the repository-wide one.
LABEL org.opencontainers.image.licenses="GPL-3.0-only"
USER wa
VOLUME /data
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD ["wa-bridge", "health"]
ENTRYPOINT ["wa-bridge"]
