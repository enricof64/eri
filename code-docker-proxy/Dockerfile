# code-docker-proxy: the ONLY holder of the host Docker socket in ERI «Code».
# A restrictive Docker Engine API proxy in front of it for code-runner
# (SPEC §25.1). Standard library only: no third-party code next to the socket.
# Build context = repository root: docker build -f code-docker-proxy/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
WORKDIR /app
COPY code-docker-proxy/docker_proxy /app/docker_proxy
# host platform profiles (ERI_HOST_PLATFORM), shared with code-runner and eri-pi
COPY apps/eri-cli/core/policy/platforms.json /app/docker_proxy/platforms.json
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "docker_proxy.server"]
