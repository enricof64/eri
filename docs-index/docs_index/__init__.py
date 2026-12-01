# SPDX-License-Identifier: AGPL-3.0-only
"""docs-index: local, offline search over technical documentation (SPEC 781).

Public corpora only. Nothing in this package opens a socket to the internet:
the only network calls are to the embedder and the reranker on the LAN.
"""
EMBED_DIM = 1024
SCHEMA_VERSION = 1
