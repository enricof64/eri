# SPDX-License-Identifier: AGPL-3.0-only
"""matrix-login-proxy: read-only fact lookup for ERI Messaggi.

Answers exactly one question over HTTP: for a bridged WhatsApp portal (a
Matrix room), which of the owner's logins is mautrix-whatsapp's own
`!wa set-preferred-login` currently pointing at, if any. See `app.py` for
why this exists at all (the fact lives only in the bridge's Postgres and is
not published anywhere a Matrix client can read, verified live 2026-11-09:
neither `m.bridge`/`m.space.child` room state nor the bridge's provisioning
API expose it).
"""
from __future__ import annotations

__version__ = "1.0.0"
