# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM node:20.20.2-bookworm-slim@sha256:2cf067cfed83d5ea958367df9f966191a942351a2df77d6f0193e162b5febfc0
# Exact version (it was unpinned: same failure class as the 2026-10-14
# agentmemory outage). The package is self-contained: its only dependencies
# are its own per-platform binaries, pinned to the same version upstream.
ARG CODEGRAPH_VERSION=1.6.2
RUN npm install -g "@colbymchenry/codegraph@${CODEGRAPH_VERSION}"
WORKDIR /repos
# codegraph uses stdio MCP transport (no HTTP server mode).
# Container stays alive; Claude Code wires via:
#   claude mcp add codegraph -s project --command "docker exec -i codegraph codegraph serve --mcp"
ENTRYPOINT ["tail", "-f", "/dev/null"]
