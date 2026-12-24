# SPDX-License-Identifier: MPL-2.0
"""Client of `attachment-gate`: the only way an inbound e-mail attachment may reach the assistant.

brain-assist never opens, parses or even stores such a file. It hands the bytes to the gate (quarantine, clamd,
one-shot sandbox) and gets back either a verdict with a reason, or a bounded extract that it shows to the model as
untrusted data with its provenance (`untrusted.wrap_untrusted`). Design:
docs/design/2026-12-06-mail-attachment-sandbox.md.

- `ATTACH_GATE_URL` empty = the feature is off and `enabled()` is False: callers must then NOT fall back to reading the
  attachment themselves; they list its name and say it was not opened.
- `channel` / `trust` / `media_kind` / `mime` say where the file came from and how far the SENDER is trusted; the
  caller derives `trust` from its own identity data (`trusted` only for a configured contact), never from the file.
  `Verdict.mode == "av_only"` means: scanned and clean, NOT opened: the caller may then use the file itself.
- Fails closed: any error, timeout or malformed answer is `verdict="blocked"`, never a partial extract.
- `owner` is the person whose mailbox received the file, from the caller's identity (never from the message).
- Blocking (httpx sync): callers run it in a thread.
"""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from urllib.parse import quote
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from .untrusted import wrap_untrusted

log = logging.getLogger("brain-assist.attachment-gate")


@dataclass
class Verdict:
    verdict: str                     # delivered | rejected | blocked
    mode: str = ""                   # sandbox: `text`/`images` are the extract; av_only: clean, the caller may use the file
    reason: str = ""
    sha256: str = ""
    kind: str = ""
    text: str = ""                   # wrapped as untrusted, ready for the model ("" unless delivered)
    images: List[Dict[str, Any]] = field(default_factory=list)   # re-encoded, base64 PNG, already safe
    extract: str = ""                # the bare cleaned text (no untrusted wrapper) for the `mail_index` channel ONLY: it is
                                     # indexed, never shown to a model; "" for every other channel and unless delivered


def _label(value: str, limit: int = 60) -> str:
    """A name or sender (attacker-controlled on a public mailbox) as a one-line label that cannot carry markup,
    control, bidi or format characters into the data-block header."""
    t = "".join(" " if unicodedata.category(c) in ("Zl", "Zp") else c
                for c in str(value or "") if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn")
                or c in "\n\t")
    t = re.sub(r"[<>\"'`]", "", t)
    return re.sub(r"\s+", " ", t).strip()[:limit]


def name_label(value: str, limit: int = 120) -> str:
    """A file or folder name as the model must see it to use it again: exactly as stored (apostrophes, quotes,
    parentheses, accents kept), minus what could break the line or the data block around it: control, format
    (bidi), surrogate, private and unassigned characters, line/paragraph separators, `<`, `>` and backticks.
    Use for names the model passes back in a path; `_label` stays for sender/header labels."""
    t = "".join(" " if unicodedata.category(c) in ("Zl", "Zp") or c in "\n\t" else c
                for c in unicodedata.normalize("NFC", str(value or ""))
                if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn") or c in "\n\t")
    return re.sub(r"[<>`]", "", t).strip()[:limit]


def base_url() -> str:
    return os.getenv("ATTACH_GATE_URL", "").strip().rstrip("/")


def _token() -> str:
    path = os.getenv("ATTACH_GATE_TOKEN_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return os.getenv("ATTACH_GATE_TOKEN", "").strip()


def enabled() -> bool:
    return bool(base_url() and _token())


def scan(owner: str, name: str, data: bytes, *, sender: str = "", channel: str = "mail", trust: str = "unknown",
         media_kind: str = "file", mime: str = "",
         transport: Optional[httpx.BaseTransport] = None) -> Verdict:
    if not enabled():
        return Verdict("blocked", reason="gate_not_configured")
    try:
        with httpx.Client(timeout=float(os.getenv("ATTACH_GATE_TIMEOUT_S", "150") or 150), transport=transport) as c:
            # identifying values go in headers, percent-encoded: never in a URL, so never in an access log
            r = c.post(f"{base_url()}/v1/scan", content=data,
                       headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/octet-stream",
                                "X-Attach-Owner": quote(owner, safe=""), "X-Attach-Name": quote(name[:200], safe=""),
                                "X-Attach-Sender": quote(sender[:200], safe=""),
                                "X-Attach-Channel": quote(channel[:20], safe=""),
                                "X-Attach-Trust": "trusted" if trust == "trusted" else "unknown",
                                "X-Attach-Media-Kind": quote(media_kind[:20], safe=""),
                                "X-Attach-Mime": quote(mime[:100], safe="")})
        if channel == "share" and r.status_code == 413:      # a file over the cap is a refusal, not an outage
            return Verdict("rejected", reason="too_large")
        r.raise_for_status()
        j = r.json()
        v = j.get("verdict")
        if v not in ("delivered", "rejected", "blocked"):
            raise ValueError("bad verdict")
        text = ""
        bare = ""
        if v == "delivered" and j.get("mode") != "av_only":
            if channel == "mail_index":
                bare = str(j.get("extract", ""))[:400_000]
            sha = re.sub(r"[^0-9a-f]", "", str(j.get("sha256", "")))[:16]
            note = f"file {_label(name)} from {_label(sender)}, sha256 {sha}, opened in a sandbox"
            text = wrap_untrusted(f"{_label(channel, 12)} attachment", str(j.get("extract", "")), note)
        return Verdict(v, mode=str(j.get("mode", ""))[:10], reason=str(j.get("reason", ""))[:64],
                       sha256=str(j.get("sha256", ""))[:64], kind=str(j.get("kind", ""))[:16], text=text,
                       images=list(j.get("images") or [])[:1] if v == "delivered" else [], extract=bare)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("attachment gate failed: %s", type(e).__name__)
        return Verdict("blocked", reason="gate_unavailable")
