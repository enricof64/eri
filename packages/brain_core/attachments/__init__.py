# SPDX-License-Identifier: AGPL-3.0-only
"""Safe handling of inbound e-mail attachments (design: docs/design/2026-12-06-mail-attachment-sandbox.md).

An attachment is never opened by the agent. It goes through: quarantine, policy (magic bytes, allowlist),
antivirus (clamd), and a one-shot sandbox that returns a bounded JSON extract; only that extract, wrapped as
UNTRUSTED data with its provenance, reaches the model.

`policy` and `textclean` are stdlib only. `extractors` imports Pillow / pypdf / PyYAML lazily and runs only inside
the sandbox image (or in tests).
"""

