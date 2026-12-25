# code-gateway: the egress gateway of the ERI Code sandboxes (docs/dev/eri-code-egress-gateway.md), in its OWN image.
#
# The sandboxes' only peer on their internal network: a CONNECT-only HTTP proxy with a host allowlist, a DNS forwarder
# that answers allowlisted names only, a per-session ledger. Standard library only, no pip packages, no docker CLI,
# no git, no shell tools beyond the base image. Runs as an unprivileged user with every capability dropped; the DNS
# port (53/udp) is opened by the compose file with a namespaced sysctl, not by a capability.
# The modules are COPIED from code-runner/code_runner: tests/test_gateway_image.py fails when `gateway` starts
# importing a module that is not copied here (or a non-stdlib one), or when a copied module is never imported.
# `gateway_fetch.py` (the page fetch the RUNNER calls) is deliberately not here.
#
# Build context = repository root: docker build -f code-gateway/Dockerfile .
# Base image pinned to version AND digest (docs/dev/pinning.md), the same one as code-runner.
FROM python:3.14.8-slim-bookworm@sha256:48b13b003dda20b16f9442b8475aa05fe21bf6579a8c881db92ffb4d8fd20f83
# pip, setuptools and wheel are build tools: the gateway never installs anything at run time.
RUN python -m pip uninstall -y -q pip setuptools wheel 2>/dev/null; \
    rm -rf /usr/local/lib/python3.14/ensurepip /root/.cache
WORKDIR /app
COPY code-runner/code_runner/__init__.py code-runner/code_runner/gateway.py code-runner/code_runner/gateway_dns.py \
     /app/code_runner/
RUN python -m compileall -q /app/code_runner
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
EXPOSE 3128
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/health' % os.environ.get('CODE_GATEWAY_PORT', '3128'), timeout=3)"]
CMD ["python", "-m", "code_runner.gateway"]
