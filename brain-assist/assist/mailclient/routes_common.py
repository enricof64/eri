# SPDX-License-Identifier: MPL-2.0
"""What every ERI Mail route shares (SPEC §941.8): the person-only gate, the per-person rate limit, mailbox lookup by id (another
person's mailbox is a 404), stable error codes."""
from __future__ import annotations

import re
from typing import Any

from .. import attachment_files as af
from .. import mail_card
from ..auth import Principal
from ..errors import ApiError
from . import backend as B
from . import crypto, enabled, service as V

_STATUS = {"mail.not_found": 404, "mail.bad_cursor": 400, "mail.needs_reauth": 409, "mail.rate_limited": 429,
           "mail.not_enabled": 403, "mail.forbidden_message": 403, "mail.login_failed": 502, "mail.unreachable": 502, "mail.provider": 502,
           "mail.tls_required": 502, "mail.attachment_too_large": 413, "mail.archive_only": 404, "mail.file_readonly": 409,
           "mail.unsupported": 409}
_MSG = {"mail.needs_reauth": "the provider no longer accepts this connection: reconnect the mailbox in Settings",
        "mail.rate_limited": "the provider asked to slow down: try again in a minute",
        "mail.login_failed": "the mail server refused the login: check the app password in Settings",
        "mail.unreachable": "the mail server could not be reached", "mail.provider": "the provider did not answer correctly",
        "mail.not_found": "not found", "mail.bad_cursor": "this page cursor does not fit this list",
        "mail.not_enabled": "mail access is not enabled for this account",
        "mail.forbidden_message": "the provider refuses to let this message be read",
        "mail.attachment_too_large": "this attachment is over the size limit",
        "mail.archive_only": "this archive keeps no copy of the message text", "mail.file_readonly": "an archive from a file is read only",
        "mail.unsupported": "this mailbox does not offer that"}



def _person(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "mail.disabled", "ERI Mail is not enabled on this server")
    return mail_card.require_person(p)


def _rate(uid: str, what: str, per_min: int) -> None:
    if not af.rate_ok(f"mailclient:{what}:{uid}", per_min):
        raise ApiError(429, "mail.rate", "too many requests, slow down")


def _err(e: B.MailError) -> ApiError:
    return ApiError(_STATUS.get(e.code, 502), e.code, _MSG.get(e.code, "the mail request failed"))


async def _box(uid: str, mailbox_id: str, *, read: bool = False) -> V.Box:
    """The person's mailbox by id. `read=True` is passed ONLY by the routes that read (folders, list, thread, message, HTML): the assistant's own
    mailbox, which is set up on the server, opens for those and for nothing else."""
    box = await V.box_of(uid, mailbox_id)
    if box is None:
        raise ApiError(404, "mail.mailbox", "that mailbox is not yours")
    if not box.supported and not box.is_file and not (read and getattr(box, "agent_readable", False)):
        raise ApiError(409, "mail.unsupported", "this mailbox is set up on the server itself, not through your connections, so it cannot be opened here yet")
    return box


def _check_ref(v: str, rx: str = r"^[A-Za-z0-9_.:~=-]{1,300}$") -> str:
    if not re.match(rx, v or ""):
        raise ApiError(404, "mail.not_found", "not found")
    return v


async def _guard(coro):
    try:
        return await coro
    except B.MailError as e:
        raise _err(e) from None
    except crypto.StoreUnavailable as e:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available: live mailboxes keep working") from None


def with_extra(status: int, code: str, message: str, **extra: Any):
    """An error answer that also carries data the page needs (a plan to confirm, the id of the job that already exists). Same
    `{error: {code, message}}` body as every other error, plus the extra keys at the top level."""
    from fastapi.responses import JSONResponse
    from ..errors import body
    return JSONResponse(dict(body(code, message), **extra), status_code=status)
