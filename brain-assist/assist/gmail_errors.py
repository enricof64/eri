# SPDX-License-Identifier: MPL-2.0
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


class MessageForbidden(GmailError):
    """Google refused ONE read with a 403 that is not a throttle (not a missing scope, not a disabled API): a property of
    that message, not of the mailbox. The caller may skip it and go on."""
    code = "gmail.message_forbidden"


class NotFound(GmailError):
    code = "gmail.not_found"


class HistoryGone(GmailError):
    """The `startHistoryId` is too old (Gmail answers 404): do a full resync."""
    code = "gmail.history_gone"
