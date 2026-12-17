# Build context: the REPOSITORY ROOT.
#   docker build -f eri-mcp/Dockerfile .
# One image for the Brain MCP (eri-brain-mcp/) and the Coding MCP (eri-coding-mcp/): `python -m eri_mcp`
# runs the listeners MCP_ENDPOINTS names (default both) in one process, bearer and OAuth side by side.
# Both servers import brain_auth and brain_oauth, which live in shared/.
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM python:3.14.8-slim-trixie@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170
WORKDIR /app

COPY eri-mcp/requirements.lock .
# pip cache in a BuildKit cache mount (kept by the builder, not in the image):
# when the lock changes only the changed wheels are downloaded again.
RUN --mount=type=cache,target=/root/.cache/pip pip install --require-hashes -r requirements.lock

COPY shared/brain_auth.py /app/brain_auth.py
COPY shared/brain_oauth.py /app/brain_oauth.py
COPY shared/mcp_factory.py /app/mcp_factory.py
COPY shared/compat_env.py /app/compat_env.py
# The module table, byte for byte (stdlib only): which optional tools to advertise (ERI_MODULES).
COPY packages/brain_core/modules.py /app/brain_modules.py
# The whole service directories, not file by file: on 2026-10-20 a new module
# (eri-brain-api/app_login.py) was missing from a file-by-file list and the image
# crash-looped. Tests and fixtures are left out by .dockerignore.
COPY eri-brain-mcp/ /app/brain_mcp/
COPY eri-coding-mcp/ /app/coding_mcp/
COPY eri-mcp/eri_mcp/ /app/eri_mcp/

# Not root (security audit 2026-12-04): nothing here is written, the repos and graphs volumes are read-only.
# The coding listener runs graphify as a child process of the same uid; HOME=/tmp is where it may write.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin eri
ENV HOME=/tmp
USER 10001:10001

# `curl` is not installed: the check is python's (every listener of this configuration accepts a connection).
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=5 CMD ["python", "-m", "eri_mcp", "--check"]
CMD ["python", "-m", "eri_mcp"]
