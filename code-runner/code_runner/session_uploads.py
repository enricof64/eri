# SPDX-License-Identifier: MPL-2.0
"""File uploads and attachments of a session."""

from __future__ import annotations

import base64
import os
import stat
import re
from typing import Any, Dict, List

from . import workspace
from .paths import PathError
from .session_model import (
    Session,
)


class UploadsMixin:
    """File uploads and attachments of a session."""

    # ── uploaded files (SPEC §25.18) ────────────────────────────────────────
    UPLOAD_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._\-]{0,190}$")
    IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
    IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
    MAX_FILE_BYTES = 25 * 1024 * 1024
    MAX_UPLOAD_TOTAL_BYTES = 100 * 1024 * 1024
    MAX_ATTACHMENTS = 10

    @staticmethod
    def _clean_upload_name(name: str) -> str:
        from .sessions import Manager  # lazy: sessions imports this module
        n = os.path.basename((name or "").strip())
        if not n or n.startswith(".") or not Manager.UPLOAD_NAME_RX.match(n):
            raise PathError("code.file_name", f"unsafe or invalid file name: {name!r}")
        return n

    @staticmethod
    def _uploads(sess: Session) -> str:
        """The session's `.uploads` dir. It sits in the agent-writable workspace:
        a symlink there is refused, never followed (SPEC §25.18)."""
        d = workspace.uploads_dir(sess.ws)
        if os.path.islink(d):
            raise PathError("path.outside", f"{workspace.UPLOAD_DIR} is a symlink")
        return d

    @staticmethod
    def _upload_file(d: str, n: str) -> str:
        """A file in `.uploads`: not a symlink, and its realpath stays inside
        the realpath of `.uploads` (SPEC §25.18)."""
        p = os.path.join(d, n)
        if os.path.islink(p) or \
                not os.path.realpath(p).startswith(os.path.realpath(d) + os.sep):
            raise PathError("path.outside", f"{n} is not a regular file in {workspace.UPLOAD_DIR}")
        return p

    def store_file(self, sid: str, name: str, data: bytes) -> Dict[str, Any]:
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise RuntimeError("session is closed")
        n = self._clean_upload_name(name)
        if len(data) > self.MAX_FILE_BYTES:
            raise PathError("code.file_too_large",
                            f"file is {len(data)} bytes, the maximum is {self.MAX_FILE_BYTES}")
        d = self._uploads(sess)
        total = sum(os.lstat(os.path.join(d, x)).st_size for x in os.listdir(d)) \
            if os.path.isdir(d) else 0
        if total + len(data) > self.MAX_UPLOAD_TOTAL_BYTES:
            raise PathError("code.file_too_large",
                            f"the session's uploaded files would exceed {self.MAX_UPLOAD_TOTAL_BYTES} bytes")
        os.makedirs(d, exist_ok=True)
        p = self._upload_file(d, n)
        # O_NOFOLLOW: a symlink planted after the check is still never written through
        # O_NONBLOCK: a FIFO planted by the sandbox fails at once (ENXIO) instead of wedging this thread; and only a
        # regular file is ever written (O_TRUNC is applied after the type check, so it is not used on the open).
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
        except OSError:
            raise PathError("path.outside", f"{n} is not a regular file in {workspace.UPLOAD_DIR}")
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise PathError("path.outside", f"{n} is not a regular file in {workspace.UPLOAD_DIR}")
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        workspace.exclude_uploads(sess.ws, self.s)
        return {"ok": True, "name": n, "size": len(data)}

    def file_path(self, sid: str, name: str) -> str:
        sess = self.get(sid)
        n = self._clean_upload_name(name)
        p = self._upload_file(self._uploads(sess), n)
        if not os.path.isfile(p):
            raise PathError("code.file_missing", f"{n} is not in the session's .uploads")
        return p

    def _model_sees(self, sess: Session) -> bool:
        """Check if the current model (or the main model) can see images."""
        model_id = sess.current_model or sess.model
        for m in sess.models:
            if m.get("id") == model_id:
                return bool(m.get("vision"))
        return False

    def _attachment_info(self, sess: Session, names: List[str]) -> List[Dict[str, Any]]:
        """The attachments of a message, checked against the session's .uploads."""
        if len(names) > self.MAX_ATTACHMENTS:
            raise PathError("code.too_many_files", f"at most {self.MAX_ATTACHMENTS} attachments per message")
        out: List[Dict[str, Any]] = []
        d = self._uploads(sess)
        for raw in names:
            n = self._clean_upload_name(raw)
            p = self._upload_file(d, n)
            if not os.path.isfile(p):
                raise PathError("code.file_missing", f"{n} is not in the session's .uploads")
            st = os.lstat(p)
            out.append({"name": n, "image": os.path.splitext(n)[1].lower() in self.IMAGE_EXT,
                        "size": st.st_size})
        return out

    @staticmethod
    def _attachment_note(atts: List[Dict[str, Any]], vision: bool = True) -> str:
        if not atts:
            return ""
        names = ", ".join(f"{workspace.UPLOAD_DIR}/{a['name']}" for a in atts)
        # Check if there are any images and the model cannot see them
        has_images = any(a.get("image") for a in atts)
        if not vision and has_images:
            return (f"[Files uploaded with this message, in the workspace: {names}. "
                    f"The current model cannot see images: do not try OCR or install packages to read them; "
                    f"tell the user to switch to a model that sees images, or ask them to paste the text.]")
        non_images = [a for a in atts if not a.get("image")]
        if vision and has_images:
            # the image bytes themselves travel alongside this note (see
            # `_attachment_images` / the engine's `images` field) — no tool call
            # needed, and that is true whether this is the first message of the
            # task or a follow-up sent while the agent is mid-task.
            img_names = ", ".join(a["name"] for a in atts if a.get("image"))
            note = f"[Image(s) attached with this message, sent directly to you: {img_names}.]"
            if non_images:
                other_names = ", ".join(f"{workspace.UPLOAD_DIR}/{a['name']}" for a in non_images)
                note += (f" [Other files uploaded with this message, in the workspace: {other_names}. "
                        f"Read them with your read tool.]")
            return note
        return (f"[Files uploaded with this message, in the workspace: {names}. "
                f"Read them with your read tool — images reach the model.]")

    def _attachment_images(self, sess: Session, atts: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Base64 + mimeType for every image attachment, in the shape the engine's
        `images` RPC field expects — read once here instead of leaving it to the
        model to call its own read tool, which a busy mid-task model unreliably
        does (SPEC: a follow-up's images reach the model exactly like a fresh
        message's)."""
        out: List[Dict[str, str]] = []
        d = self._uploads(sess)
        for a in atts:
            if not a.get("image"):
                continue
            mime = self.IMAGE_MIME.get(os.path.splitext(a["name"])[1].lower())
            if not mime:
                continue
            p = self._upload_file(d, a["name"])
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            out.append({"data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
        return out
