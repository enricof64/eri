# SPDX-License-Identifier: AGPL-3.0-only
"""WhatsApp media vetting: the hook between the WhatsApp channel and `attachment-gate` (SPEC §844.3).

Active only when `ATTACH_GATE_URL` is set (until then WhatsApp behaves as before). For every message that carries
downloaded media (`media_b64`: today voice notes and images):

1. `MediaGate` (rate limit per number; a stranger's media is only taken if that number wrote text first);
2. the gate: quarantine + antivirus ALWAYS; for a stranger also the sandbox. A trusted contact or the owner's own
   number gets `av_only` by default (`ATTACH_TRUSTED_MODE`);
3. anything but `delivered` drops the media. The conversation goes on with the text of the message, if any.

Stranger = WhatsApp "secretary" role without the trusted flag. The bridge cannot know trust, so it still downloads
audio and images into memory (capped); what is enforced here is that nothing is OPENED, transcribed or shown to a
model before the gate says so. Blocking (httpx sync): call it in a thread.
"""
from __future__ import annotations

import base64
import binascii
import logging
import hashlib
import os
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Dict, Optional

from .. import attachment_gate

log = logging.getLogger("brain-assist.wa-media")

# Mirrors of brain_core/attachments/channels.py: the brain-assist image carries no part of that package
# (tests/test_image_imports.py), so the two words the gate understands are spelled here.
TRUST_UNKNOWN, TRUST_TRUSTED = "unknown", "trusted"
R_UNREQUESTED, R_RATE = "media_unrequested", "media_rate_limited"
_MB = 1024 * 1024

#: the WhatsApp message kinds that carry media the bridge downloads today
_MEDIA_KIND = {"audio": "audio", "image": "image"}


class MediaGate:
    """In-memory, per sender: media only after the sender wrote text, and a rate limit. Senders are kept by hash and the
    table is bounded. Strangers get the strict numbers; `trusted` skips the "asked for" rule only."""

    def __init__(self, per_hour: int = 3, per_day: int = 10, bytes_per_day: int = 30 * _MB,
                 text_window_s: int = 24 * 3600, max_senders: int = 10_000, now=time.time):
        self.per_hour, self.per_day, self.bytes_per_day = per_hour, per_day, bytes_per_day
        self.text_window_s, self.max_senders, self._now = text_window_s, max_senders, now
        self._text: "OrderedDict[str, float]" = OrderedDict()
        self._media: "OrderedDict[str, list]" = OrderedDict()

    @staticmethod
    def _key(sender: str) -> str:
        return hashlib.sha256(str(sender).encode("utf-8")).hexdigest()[:24]

    def _trim(self, d: OrderedDict) -> None:
        while len(d) > self.max_senders:
            d.popitem(last=False)

    def note_text(self, sender: str) -> None:
        k = self._key(sender)
        self._text[k] = self._now()
        self._text.move_to_end(k)
        self._trim(self._text)

    def check(self, sender: str, size: int, trust: str = TRUST_UNKNOWN) -> Optional[str]:
        """None = allowed (and counted); otherwise the reason. Call once per media, before downloading it."""
        k, now = self._key(sender), self._now()
        if trust != TRUST_TRUSTED and now - self._text.get(k, -1e18) > self.text_window_s:
            return R_UNREQUESTED
        hist = [(t, n) for t, n in self._media.get(k, []) if now - t < 86400]
        per_hour = sum(1 for t, _ in hist if now - t < 3600)
        mult = 4 if trust == TRUST_TRUSTED else 1
        if per_hour >= self.per_hour * mult or len(hist) >= self.per_day * mult \
                or sum(n for _, n in hist) + size > self.bytes_per_day * mult:
            self._media[k] = hist
            return R_RATE
        hist.append((now, size))
        self._media[k] = hist
        self._media.move_to_end(k)
        self._trim(self._media)
        return None




@dataclass
class Vet:
    action: str          # use | drop
    reason: str = ""


def _owner() -> str:
    """One bridge = one WhatsApp account = one owner namespace in the gate (quarantine and audit)."""
    return os.getenv("ATTACH_WA_OWNER", "").strip() or "whatsapp-account"


class MediaVetter:
    def __init__(self, gate: Optional[MediaGate] = None):
        self.gate = gate or MediaGate()

    @staticmethod
    def _who(msg: Dict[str, Any]) -> str:
        return str(msg.get("sender") or msg.get("chat") or "")

    def note_text(self, msg: Dict[str, Any]) -> None:
        """A number that writes text has "asked" for a conversation: its media is then accepted for a day."""
        if (msg.get("kind") or "text") == "text" and (msg.get("text") or "").strip():
            self.gate.note_text(self._who(msg))

    def vet(self, msg: Dict[str, Any], trusted: bool) -> Vet:
        """`trusted`: a configured contact or the owner's own number. Never raises: a failure drops the media."""
        if not msg.get("media_b64"):
            return Vet("use")
        if not attachment_gate.enabled():
            return Vet("use", "gate_off")                       # feature off: behaviour as before
        trust = TRUST_TRUSTED if trusted else TRUST_UNKNOWN
        try:
            raw = base64.b64decode(msg["media_b64"], validate=False)
        except (binascii.Error, ValueError):
            return Vet("drop", "media_undecodable")
        mime = str(msg.get("media_mime") or "")
        kind = _MEDIA_KIND.get(str(msg.get("kind") or ""), "other")
        why = self.gate.check(self._who(msg), len(raw), trust)
        if why:
            return Vet("drop", why)
        sender = "WhatsApp contact" if trusted else "WhatsApp, unknown number"      # never the number itself
        v = attachment_gate.scan(_owner(), f"wa-{kind}", raw, sender=sender, channel="whatsapp", trust=trust,
                                 media_kind=kind, mime=mime)
        if v.verdict == "delivered":
            return Vet("use", v.mode)
        return Vet("drop", v.reason or v.verdict)
