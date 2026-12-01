# SPDX-License-Identifier: AGPL-3.0-only
"""code-docker-proxy: a restrictive Docker Engine API proxy for code-runner.

It is the only holder of the host Docker socket. code-runner talks to it
(DOCKER_HOST) and can do exactly what it needs to run sandboxes and nothing
else: every request is matched against an allowlist of endpoints, container
create bodies are validated field by field, and existing containers can be
touched only when they carry the sandbox label. See `rules.py`.
"""

__version__ = "1.0.0"
