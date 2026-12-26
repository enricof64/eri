# code-runner: drives the ERI «Code» sandboxes with the docker CLI.
# Same image, two roles:
#   python -m code_runner.api     control API (DOCKER_HOST = code-docker-proxy,
#                                 never the raw host socket: SPEC §25.1)
#   python -m code_runner.egress  LLM egress proxy (no Docker access at all)
#   python -m code_runner.hostd   code-hostd: host broker for the host_* tools
#                                 (pid: host, privileged, network none; uses
#                                 nsenter from util-linux, already in the base
#                                 image: SPEC §27.7)
# Build context = repository root: docker build -f code-runner/Dockerfile .
FROM docker:27.5.1-cli@sha256:851f91d241214e7c6db86513b270d58776379aacc5eb9c4a87e5b47115e3065c AS dockercli

# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY code-runner/requirements.lock /app/requirements.lock
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r /app/requirements.lock
COPY code-runner/code_runner /app/code_runner
# privacy-guard, run before every push (docs/dev/privacy-guard.md): one file, stdlib only
COPY scripts/privacy-guard/privacy_guard.py /app/code_runner/privacy_guard.py
# the session-mode prompts, shared with the eri CLI (apps/eri-cli/core, ADR 0006)
COPY apps/eri-cli/core/prompts /app/code_runner/prompts
COPY apps/eri-cli/core/policy/platforms.json /app/code_runner/platforms.json
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "code_runner.api"]
