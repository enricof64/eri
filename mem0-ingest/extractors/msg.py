# SPDX-License-Identifier: AGPL-3.0-only
"""Text of an Outlook ``.msg`` file, read with ``olefile`` (BSD-2-Clause).

A ``.msg`` is an OLE compound file; every MAPI property of the message is a
stream named ``__substg1.0_<TAG><TYPE>`` (MS-OXMSG §2.1). We need a handful:
subject, sender, recipients, date and the body. The body is taken from the
first representation present, in the order Outlook itself prefers for
plain-text consumers: plain text -> HTML (converted with BeautifulSoup) ->
compressed RTF (``compressed_rtf``, MIT, then ``striprtf``, BSD-3).

``extract-msg`` (GPL-3.0) is no longer needed. If an operator installs it
(build arg ``INGEST_EXTRAS=extract-msg``) and sets ``MSG_ENGINE=extract-msg`` it is used
instead; the default image does not ship it.
"""
from __future__ import annotations

import datetime as _dt
import io
import logging
import os
import re
import struct

log = logging.getLogger("extractors.msg")

ENGINE = (os.getenv("MSG_ENGINE") or "auto").strip().lower()

PT_UNICODE, PT_STRING8, PT_BINARY = 0x001F, 0x001E, 0x0102
PR_SUBJECT = 0x0037
PR_CLIENT_SUBMIT_TIME = 0x0039
PR_SENDER_NAME = 0x0C1A
PR_SENDER_EMAIL = 0x0C1F
PR_DISPLAY_CC = 0x0E03
PR_DISPLAY_TO = 0x0E04
PR_MESSAGE_DELIVERY_TIME = 0x0E06
PR_BODY = 0x1000
PR_RTF_COMPRESSED = 0x1009
PR_HTML = 0x1013
PR_INTERNET_CPID = 0x3FDE
PR_MESSAGE_CODEPAGE = 0x3FFD
PR_SENDER_SMTP = 0x5D01
PR_SENT_REPRESENTING_SMTP = 0x5D02
PR_SMTP_ADDRESS = 0x39FE
PR_EMAIL_ADDRESS = 0x3003
PR_DISPLAY_NAME = 0x3001
PR_RECIPIENT_TYPE = 0x0C15
PR_TRANSPORT_HEADERS = 0x007D

_MAX_STREAM = 32 * 1024 * 1024


class _Msg:
    def __init__(self, ole, prefix: str = ""):
        self.ole = ole
        self.prefix = prefix
        self.props = self._fixed_props()
        cp = self.props.get(PR_INTERNET_CPID) or self.props.get(PR_MESSAGE_CODEPAGE)
        self.codepage = f"cp{cp}" if cp else "cp1252"
        if cp == 65001:
            self.codepage = "utf-8"

    def _stream(self, name: str) -> bytes | None:
        path = f"{self.prefix}{name}"
        if not self.ole.exists(path):
            return None
        if self.ole.get_size(path) > _MAX_STREAM:
            return None
        return self.ole.openstream(path).read()

    def _fixed_props(self) -> dict:
        """Fixed-size properties (ints, times) from __properties_version1.0."""
        raw = self._stream("__properties_version1.0")
        out: dict = {}
        if not raw:
            return out
        header = 32 if not self.prefix else 8   # top-level message vs recipient/attachment
        for off in range(header, len(raw) - 15, 16):
            ptype, tag = struct.unpack_from("<HH", raw, off)
            value = raw[off + 8: off + 16]
            if ptype == 0x0003:                       # PT_LONG
                out[tag] = struct.unpack_from("<i", value)[0]
            elif ptype == 0x0040:                     # PT_SYSTIME
                ft = struct.unpack_from("<Q", value)[0]
                if ft:
                    try:
                        out[tag] = _dt.datetime(1601, 1, 1, tzinfo=_dt.timezone.utc) + _dt.timedelta(microseconds=ft // 10)
                    except OverflowError:
                        pass
        return out

    def string(self, tag: int) -> str:
        raw = self._stream(f"__substg1.0_{tag:04X}{PT_UNICODE:04X}")
        if raw is not None:
            return raw.decode("utf-16-le", errors="replace").rstrip("\x00")
        raw = self._stream(f"__substg1.0_{tag:04X}{PT_STRING8:04X}")
        if raw is not None:
            try:
                return raw.decode(self.codepage, errors="replace").rstrip("\x00")
            except LookupError:
                return raw.decode("cp1252", errors="replace").rstrip("\x00")
        return ""

    def binary(self, tag: int) -> bytes | None:
        return self._stream(f"__substg1.0_{tag:04X}{PT_BINARY:04X}")


def _html_to_text(html: bytes | str, codepage: str) -> str:
    from bs4 import BeautifulSoup
    if isinstance(html, bytes):
        soup = BeautifulSoup(html, "html.parser", from_encoding=None)
    else:
        soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


_MAX_RTF_COMPRESSED = 8 * 1024 * 1024
_MAX_RTF_RAW = 64 * 1024 * 1024


def _rtf_to_text(compressed: bytes) -> str:
    try:
        import compressed_rtf
        from striprtf.striprtf import rtf_to_text
    except ImportError:
        return ""
    # compressed-rtf trusts the header and has no output cap: a reference token expands 2
    # bytes into up to 17, so the output is bounded by ~8.5x the input, but the loop is
    # pure Python. Bound the input and the size the header claims, and skip (not truncate).
    if len(compressed) > _MAX_RTF_COMPRESSED or (
            len(compressed) >= 8 and int.from_bytes(compressed[4:8], "little") > _MAX_RTF_RAW):
        log.warning("msg: compressed RTF body over %d/%d bytes, skipped", _MAX_RTF_COMPRESSED, _MAX_RTF_RAW)
        return ""
    rtf = compressed_rtf.decompress(compressed).decode("latin-1", errors="replace")
    m = re.search(r"\\fromhtml1", rtf)
    text = rtf_to_text(rtf, errors="ignore")
    if m:
        # HTML encapsulated in RTF: striprtf leaves the HTML markup in place.
        return _html_to_text(text, "utf-8")
    return text.strip()


def _recipients(ole) -> tuple[list[str], list[str]]:
    to, cc = [], []
    for entry in ole.listdir(streams=False, storages=True):
        if len(entry) != 1 or not entry[0].startswith("__recip_version1.0_"):
            continue
        r = _Msg(ole, prefix=f"{entry[0]}/")
        name = r.string(PR_DISPLAY_NAME)
        addr = r.string(PR_SMTP_ADDRESS) or r.string(PR_EMAIL_ADDRESS)
        if addr and "@" not in addr:
            addr = ""                                  # Exchange X.500 DN, not useful
        who = f"{name} <{addr}>" if name and addr and name != addr else (name or addr)
        if not who:
            continue
        (cc if r.props.get(PR_RECIPIENT_TYPE) == 2 else to).append(who)
    return to, cc


def _header(headers: str, name: str) -> str:
    m = re.search(rf"^{name}:[ \t]*(.*(?:\r?\n[ \t].*)*)", headers, re.I | re.M)
    if not m:
        return ""
    value = re.sub(r"\r?\n[ \t]+", " ", m.group(1)).strip()
    try:
        from email.header import decode_header, make_header
        return str(make_header(decode_header(value)))
    except Exception:
        # An undecodable RFC 2047 word: let the caller use the MAPI properties.
        return "" if "=?" in value else value


def _olefile_text(data: bytes) -> str:
    import olefile
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        m = _Msg(ole)
        headers = m.string(PR_TRANSPORT_HEADERS)
        subject = m.string(PR_SUBJECT) or _header(headers, "Subject")
        name = m.string(PR_SENDER_NAME)
        addr = m.string(PR_SENDER_SMTP) or m.string(PR_SENT_REPRESENTING_SMTP) or m.string(PR_SENDER_EMAIL)
        if addr and "@" not in addr:
            addr = ""
        sender = _header(headers, "From") or (f"{name} <{addr}>" if name and addr and name != addr else (name or addr))
        to_list, cc_list = _recipients(ole)
        to = _header(headers, "To") or "; ".join(to_list) or m.string(PR_DISPLAY_TO)
        cc = _header(headers, "Cc") or "; ".join(cc_list) or m.string(PR_DISPLAY_CC)
        when = m.props.get(PR_CLIENT_SUBMIT_TIME) or m.props.get(PR_MESSAGE_DELIVERY_TIME)

        body = m.string(PR_BODY).strip()
        if not body:
            html = m.binary(PR_HTML)
            if html is None:
                html_s = m.string(PR_HTML)
                html = html_s.encode("utf-8") if html_s else None
            if html:
                body = _html_to_text(html, m.codepage)
        if not body:
            rtf = m.binary(PR_RTF_COMPRESSED)
            if rtf:
                try:
                    body = _rtf_to_text(rtf)
                except Exception as e:
                    log.warning(f"extractors.msg: RTF body unreadable: {e}")

    parts = [f"Subject: {subject}", f"From: {sender}", f"To: {to}"]
    if cc:
        parts.append(f"Cc: {cc}")
    if when:
        parts.append(f"Date: {when.strftime('%Y-%m-%d %H:%M')}")
    parts.append(body)
    return "\n".join(parts).replace("\r\n", "\n").replace("\r", "\n").strip()


def _extract_msg_text(data: bytes) -> str:
    import tempfile
    import extract_msg as emsg  # optional, GPL-3.0; see module docstring
    with tempfile.NamedTemporaryFile(suffix=".msg", delete=False) as f:
        f.write(data)
        tmp = f.name
    try:
        msg = emsg.Message(tmp)
        try:
            parts = [f"Subject: {msg.subject or ''}", f"From: {msg.sender or ''}",
                     f"To: {msg.to or ''}", msg.body or ""]
            return "\n".join(parts).strip()
        finally:
            msg.close()
    finally:
        os.unlink(tmp)


def msg_text(data: bytes) -> str:
    if ENGINE == "extract-msg":
        try:
            return _extract_msg_text(data)
        except ImportError:
            log.warning("extractors.msg: MSG_ENGINE=extract-msg but extract-msg is not installed; using olefile")
    return _olefile_text(data)
