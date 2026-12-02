# SPDX-License-Identifier: AGPL-3.0-only
"""Errors of the Gmail read path (SPEC §824). `str(e)` is already clean: no token, no Google body."""
from . import himalaya


class GmailError(himalaya.MailError):
    """`str(e)` is already clean: no token, no Google body."""
    code = "gmail.error"


class NeedsReauth(GmailError):
    code = "gmail.needs_reauth"


class NotEnabled(GmailError):
    code = "gmail.not_enabled"


class ApiDisabled(GmailError):
    code = "gmail.api_disabled"


class ScopeMissing(GmailError):
    code = "gmail.scope_missing"


class RateLimited(GmailError):
    code = "gmail.rate_limited"


class NotFound(GmailError):
    code = "gmail.not_found"


class HistoryGone(GmailError):
    """The `startHistoryId` is too old (Gmail answers 404): do a full resync."""
    code = "gmail.history_gone"
