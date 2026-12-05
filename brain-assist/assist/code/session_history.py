# SPDX-License-Identifier: AGPL-3.0-only
"""A session's conversation in the history (category `code`): open it, append to it, change who sees it."""
from __future__ import annotations

import logging
import os
import sqlite3
from typing import Any, Dict, Optional

from ..auth import Principal

log = logging.getLogger("brain-assist.code")


# ── history (category `code`) ───────────────────────────────────────────────

def _project_folder(st: Any, owner: str, project: Dict[str, Any], space_id: str) -> Optional[str]:
    """The chat folder of a work project (SPEC §54.3), created with the
    project's name when it has none yet: a work session's conversation lives
    in its project (SPEC §55)."""
    pr = st.project_for_brain(owner, project["id"])
    if pr is None:
        try:
            pr = st.create_project(owner, project.get("name") or project.get("slug") or "Progetto",
                                   space_id=space_id, brain_project_id=project["id"])
        except sqlite3.IntegrityError:            # created meanwhile (unique per owner)
            pr = st.project_for_brain(owner, project["id"])
    return pr["id"] if pr else None


def history_start(p: Principal, sid: str, title: str, task: str, meta: Dict[str, Any],
                  project: Optional[Dict[str, Any]] = None,
                  visibility: Optional[str] = None) -> Optional[str]:
    """The session's conversation. Without a task (SPEC §28.5) it starts empty,
    titled after the project; the first message adds the task and the title.
    In a work space (SPEC §55) it is a work chat of the project's folder, with
    the session's visibility and the person as author."""
    from .. import spaces
    from ..history import service as history
    try:
        st = history.store()
        work = {}
        if spaces.space_id(p):
            work = {"space_id": spaces.space_id(p), "author": spaces.person(p),
                    "visibility": visibility or "project",
                    "project_id": _project_folder(st, p.user_id, project, spaces.space_id(p))
                    if project else None}
        conv = st.create_conversation(p.user_id, "code", title=title[:80],
                                      title_source="first_message" if task else "none",
                                      meta={"code_session_id": sid, **meta}, category="code", **work)
        if task:
            st.add_message(conv["id"], "user", task, None, channel="code")
        return conv["id"]
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: conversation not created for %s", sid)
        return None


def conversation_visibility(r: Dict[str, Any], visibility: str) -> None:
    """A work session's conversation follows its visibility (SPEC §55)."""
    cid = r.get("conversation_id")
    if not cid or not r.get("space_id"):
        return
    from ..history import service as history
    try:
        history.store().update_conversation(cid, {"visibility": visibility})
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: visibility of %s not updated", cid)


_CODE_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def _code_att(name: str) -> Dict[str, Any]:
    """One uploaded file in the history's attachments shape (the store keeps
    metadata only; the bytes live in the session's .uploads)."""
    import mimetypes
    ext = os.path.splitext(name)[1].lower()
    return {"name": name, "mime": mimetypes.guess_type(name)[0] or "",
            "size": None, "kind": "image" if ext in _CODE_IMAGE_EXT else "file"}


def history_add(cid: Optional[str], role: str, content: str, meta: Optional[Dict[str, Any]] = None) -> None:
    if not cid or not content:
        return
    from ..history import service as history
    try:
        st = history.store()
        conv = st.get_conversation(cid)
        if conv is None:
            return
        meta = dict(meta or {})
        atts = meta.pop("attachments", None)      # SPEC §25.18: the store's table, as for voice
        m = st.add_message(cid, role, content, conv.get("current_leaf_id"), channel="code", meta=meta)
        if atts:
            st.add_attachments(m["id"], cid, [_code_att(str(a)) for a in atts])
    except Exception:  # noqa: BLE001
        log.exception("code: history message not added to %s", cid)
