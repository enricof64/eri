# SPDX-License-Identifier: MPL-2.0
"""Artifacts (SPEC §18): versioned content (HTML, SVG, Mermaid, charts,
Markdown, code) the model creates with the `artifact` tool and the chat
clients show next to the conversation.

- `spec.py`   types, limits, validation (pure)
- `store.py`  SQLite store of artifacts and versions
- `tool.py`   the `artifact` server tool
- `render.py` the sandboxed viewer document (CSP, vendored renderers)
- `routes.py` REST API
"""
