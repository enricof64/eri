# SPDX-License-Identifier: AGPL-3.0-only
"""A tool server's secret kept in a FILE the operator put on the server (SPEC §891.4), so that nobody pastes a
token into a chat or a form.

`MCP_SECRET_FILES_DIR` names ONE directory; the secret of a server owned by `<owner>` must live under
`<dir>/<owner>/`, so one person's connector can never point at another person's token. The reference is the path
RELATIVE to that folder (`wf_mcp_read`, `wealthfolio/read`); it is resolved with `realpath` at the moment of use, a
symlink that leaves the folder is refused, the file must be a regular file of at most 4 KiB and its content one
line without control characters. The file is read at CALL time (a rotated token works at once, nothing is cached,
nothing is copied into the store) and its content is never returned by the API, logged or put in an error text.
Unset directory = the feature is off.
"""
from __future__ import annotations

import os
import re
import stat
from typing import Optional

MAX_BYTES = 4096
OWNER_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
REL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
PREFIX_RX = re.compile(r"^[A-Za-z0-9 ]{0,16}$")


class SecretFileError(Exception):
    """`code` is stable; the message never contains the secret nor the file's content."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def base_dir() -> str:
    return os.getenv("MCP_SECRET_FILES_DIR", "").strip()


def resolve(owner: str, rel: str) -> str:
    base = base_dir()
    if not base:
        raise SecretFileError("mcp.secret_file_off", "secret files are not enabled on this server (MCP_SECRET_FILES_DIR)")
    owner = str(owner or "").strip().lower()
    rel = str(rel or "").strip()
    if not OWNER_RX.match(owner) or not REL_RX.match(rel) or ".." in rel.split("/") or "//" in rel:
        raise SecretFileError("mcp.secret_file_path", "the secret file path is not valid")
    root = os.path.realpath(os.path.join(base, owner))
    path = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([root, path]) != root or path == root:
        raise SecretFileError("mcp.secret_file_path", "the secret file must be inside your own folder")
    return path


def read(owner: str, rel: str) -> str:
    path = resolve(owner, rel)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise SecretFileError("mcp.secret_file_missing", "the secret file cannot be read") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES:
            raise SecretFileError("mcp.secret_file_invalid", "the secret file must be a small regular file")
        raw = os.read(fd, MAX_BYTES + 1)
    except OSError:
        raise SecretFileError("mcp.secret_file_missing", "the secret file cannot be read") from None
    finally:
        os.close(fd)
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise SecretFileError("mcp.secret_file_invalid", "the secret file is not text") from None
    if not text or len(raw) > MAX_BYTES or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise SecretFileError("mcp.secret_file_invalid", "the secret file must hold one line of text")
    return text


def check(owner: str, rel: Optional[str]) -> None:
    """Raises SecretFileError unless the file can be read right now (used when the connector is saved)."""
    read(owner, rel or "")
