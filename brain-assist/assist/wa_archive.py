# SPDX-License-Identifier: AGPL-3.0-only
"""Archive state shared between WhatsApp and ERI Chat, both ways.

* A chat archived (or unarchived) on the phone reaches us as a bridge event of kind `archive`: the
  conversations of that chat are archived here too, and a conversation started later in the same chat
  begins archived.
* A WhatsApp conversation the person archives in ERI Chat archives the chat on the phone.

The last state seen per chat is kept in a small JSON file so that the echo of our own change (the bridge
resyncs after sending it) does nothing, which also ends any ping-pong between the two sides.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Dict, Optional

log = logging.getLogger("assist.wa_archive")
_LOCK = threading.Lock()


def _path() -> str:
    return os.environ.get("WA_ARCHIVE_STORE", "/data/wa_chat_archive.json")


def _load() -> Dict[str, bool]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): bool(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def state(chat: str) -> Optional[bool]:
    """The last archive state seen for a WhatsApp chat (None = never seen)."""
    return _load().get(chat)


def _remember(chat: str, archived: bool) -> bool:
    """Stores the state; False when it was already that (an echo)."""
    with _LOCK:
        d = _load()
        if d.get(chat) is archived:
            return False
        d[chat] = archived
        tmp = _path() + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, _path())
        except OSError:
            log.exception("wa archive state not saved")
        return True


def _conversations(chat: str) -> list:
    from .history import service as history
    return history.store().execute(
        "SELECT id, owner, archived FROM conversations WHERE channel='whatsapp' AND deleted_at IS NULL "
        "AND json_extract(meta, '$.chat')=?", (chat,))


def _apply_to(cid: str, archived: bool, viewer: str) -> None:
    from .history import service as history
    st = history.store()
    # the row (the owner's own archive) and, for a shared account's chat, the viewer's own state
    st.update_conversation(cid, {"archived": 1 if archived else 0})
    if viewer:
        st.set_user_state(cid, viewer, {"archived": archived})


def _apply(chat: str, archived: bool, viewer: str) -> int:
    rows = _conversations(chat)
    for c in rows:
        _apply_to(c["id"], archived, viewer)
    return len(rows)


def from_whatsapp(chat: str, archived: bool, viewer: str) -> int:
    """The phone archived or unarchived [chat]: mirror it on its conversations. Returns how many changed."""
    if not chat or not _remember(chat, bool(archived)):
        return 0
    return _apply(chat, bool(archived), viewer)


def inherits_archive(chat: str) -> bool:
    """A conversation that starts in a chat archived on the phone starts archived."""
    return bool(chat) and state(chat) is True


def _viewer() -> str:
    try:
        from .channels import identity
        return identity.config().owner_user_id
    except Exception:  # noqa: BLE001
        return ""


def start_archived(conv_id: str, chat: str) -> None:
    from .history import service as history
    st = history.store()
    st.update_conversation(conv_id, {"archived": 1})
    if _viewer():
        st.set_user_state(conv_id, _viewer(), {"archived": True})


async def to_whatsapp(conv: Dict[str, Any], archived: bool) -> bool:
    """The person archived or unarchived a WhatsApp conversation in ERI Chat: do the same on the phone.
    Best effort: never raises, a failure only leaves the phone as it was."""
    if conv.get("channel") != "whatsapp":
        return False
    chat = str((conv.get("meta") or {}).get("chat") or "")
    prev = state(chat)
    if not chat or not _remember(chat, bool(archived)):
        return False
    from .channels import whatsapp
    ch = whatsapp.CHANNEL
    if ch is None:
        _forget(chat, prev)
        return False
    try:
        await ch.bridge.archive(chat, bool(archived))
        # the other conversations of the same chat follow
        for c in _conversations(chat):
            if c["id"] != conv.get("id"):
                _apply_one(c["id"], archived)
        return True
    except Exception:  # noqa: BLE001 — ERI Chat must work whatever the phone does
        log.exception("wa archive: phone not updated")
        _forget(chat, prev)
        return False


def _forget(chat: str, prev: Optional[bool]) -> None:
    """The phone was not reached: go back to the state we had, so the next change is tried again."""
    if prev is not None:
        _remember(chat, prev)
    else:
        with _LOCK:
            d = _load()
            d.pop(chat, None)
            try:
                with open(_path(), "w", encoding="utf-8") as f:
                    json.dump(d, f)
            except OSError:
                pass


def _apply_one(cid: str, archived: bool) -> None:
    _apply_to(cid, archived, _viewer())
