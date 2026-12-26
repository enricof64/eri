# SPDX-License-Identifier: MPL-2.0
"""Sending from ERI Mail (SPEC §941.7, M5): one `Sender` interface, a Gmail-API sender and an SMTP sender."""
from .base import SendError, SendResult, Sender, message_id_for  # noqa: F401
from . import switch  # noqa: F401,E402
