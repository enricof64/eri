# SPDX-License-Identifier: MPL-2.0
"""Per-channel and per-trust policy: WHAT may be taken, and HOW it is checked. Stdlib only.

The gate is one service for every channel (mail, WhatsApp, later others). A caller states the channel, how much it
trusts the sender and what the media is; `plan()` answers with a `Plan` or a `Reject` BEFORE any byte is scanned.

Trust levels (decided by the caller from its own identity data, never from the file):

    unknown   a stranger. quarantine + antivirus + sandbox, always, no exception.
    trusted   a configured contact, or the owner's own devices.

For a trusted sender `ATTACH_TRUSTED_MODE` chooses:

    av_only   (default) quarantine + antivirus ALWAYS, but the file is not opened in the sandbox: the caller may use
              it itself (a voice note to the speech-to-text, an image to the vision model). The antivirus is not
              optional: there is no mode that skips it. Choose this when the contact is someone the owner would
              hand a USB stick to; a contact's phone can still be compromised, so av_only trades safety for features.
    sandbox   a trusted sender is treated like a stranger (strictest; the extract is the only thing delivered).

`mail_index` is an inbound mail attachment read only to build the owner's search index: always sandboxed (the trust label is
ignored), Office and OpenDocument text allowed there and nowhere else, a longer text cap.

`share` is outbound: the OWNER'S OWN files (Nextcloud, Paperless, attachments) about to be published through a share
link. Only the quarantine and the antivirus matter, so the plan is always `av_only` whatever the trust label, no type
allowlist applies (a legal dossier holds pdf, heic, docx, xlsx, audio, video, zip...: ClamAV scans the bytes whatever
they are) and the size cap is `Limits.share_max_bytes` (ATTACH_MAXSCAN_BYTES, formerly ATTACH_SHARE_MAX_BYTES, default 2000 MiB: keep it at or below
clamd's StreamMaxLength and MaxFileSize, docs/operate/share-gateway.md section 9). The caller must still treat only `delivered` as a pass. The file NAME is still checked.

The "media must be asked for" rule and the per-sender rate limit are chat behaviour and live with the WhatsApp channel
(`brain-assist/assist/channels/wa_media.py`). Link previews are never fetched anywhere in this feature.
"""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional, Tuple, Union

from .policy import FORMATS, OFFICE_KINDS, Limits, Reject

TRUST_UNKNOWN, TRUST_TRUSTED = "unknown", "trusted"
MODE_SANDBOX, MODE_AV_ONLY = "sandbox", "av_only"

R_CHANNEL = "unknown_channel"
R_MEDIA_KIND = "unsupported_media_kind"
R_MEDIA_MIME = "media_type_not_allowed"
R_MEDIA_SIZE = "media_too_large"
R_AUDIO = "audio_not_supported"
R_VIDEO = "video_not_supported"
R_NOT_ALLOWED = "kind_not_allowed_here"
CHANNEL_MAIL_INDEX = "mail_index"
#: characters of text kept per attachment for the search index (the other channels hand text to a model and keep 8-20k)
INDEX_TEXT_CHARS = 100_000

ALL_KINDS: FrozenSet[str] = frozenset(FORMATS)
_MB = 1024 * 1024


@dataclass(frozen=True)
class Plan:
    mode: str                       # sandbox | av_only
    allowed_kinds: FrozenSet[str]   # formats the sandbox may open for this request
    limits: Limits
    channel: str = "mail"
    trust: str = TRUST_UNKNOWN


@dataclass(frozen=True)
class MediaRule:
    mimes: FrozenSet[str]           # the sender's DECLARED mime (a hint only: the magic bytes decide later)
    max_bytes: int


# WhatsApp: what each kind of media may be, for a stranger and for a trusted contact.
_WA_UNKNOWN: Dict[str, MediaRule] = {
    "image": MediaRule(frozenset(("image/jpeg", "image/png", "image/webp")), 5 * _MB),
    "sticker": MediaRule(frozenset(("image/webp",)), 1 * _MB),
    "document": MediaRule(frozenset(("application/pdf", "text/plain", "text/markdown", "image/jpeg", "image/png",
                                     "image/webp")), 5 * _MB),
}
_WA_TRUSTED: Dict[str, MediaRule] = {
    "image": MediaRule(frozenset(("image/jpeg", "image/png", "image/webp", "image/gif")), 16 * _MB),
    "sticker": MediaRule(frozenset(("image/webp",)), 1 * _MB),
    "document": MediaRule(frozenset(("application/pdf", "text/plain", "text/markdown", "text/csv",
                                     "application/json", "image/jpeg", "image/png", "image/webp")), 16 * _MB),
    "audio": MediaRule(frozenset(("audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "audio/wav", "audio/webm")),
                       16 * _MB),
}
#: formats a stranger's WhatsApp file may be opened as (no code or data formats: those are for mail and trusted contacts)
_WA_UNKNOWN_KINDS = frozenset(("png", "jpeg", "webp", "pdf", "text", "markdown"))
#: kinds that never get in, with the reason that is recorded (video is not downloaded by the bridge either)
_NEVER = {"video": R_VIDEO}


def _wa_limits(base: Limits) -> Limits:
    return Limits(max_bytes=5 * _MB, max_text_bytes=256 * 1024, max_text_chars=8000, max_pdf_pages=20,
                  max_image_pixels=16_000_000, max_image_side=8000, out_image_side=1024)


def max_bytes_for(channel: str, base: Limits) -> int:
    """The largest body the gate reads for this channel (the HTTP layer needs it before the plan exists)."""
    return base.share_max_bytes if channel == "share" else base.max_bytes


def trusted_mode(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    v = str(e.get("ATTACH_TRUSTED_MODE", MODE_AV_ONLY)).strip().lower()
    return v if v in (MODE_AV_ONLY, MODE_SANDBOX) else MODE_AV_ONLY      # unknown value: the default, never "none"


def plan(channel: str, trust: str, media_kind: str = "file", mime: str = "", size: int = 0,
         base: Limits = Limits(), mode_trusted: str = MODE_AV_ONLY) -> Union[Plan, Reject]:
    """Decide how an attachment of this channel / sender trust / kind is handled. No byte has been read yet."""
    trust = TRUST_TRUSTED if trust == TRUST_TRUSTED else TRUST_UNKNOWN     # anything else is a stranger
    mime = (mime or "").split(";")[0].strip().lower()
    if channel == "mail":
        if trust == TRUST_TRUSTED and mode_trusted == MODE_AV_ONLY:
            return Plan(MODE_AV_ONLY, ALL_KINDS, base, channel, trust)
        return Plan(MODE_SANDBOX, ALL_KINDS, base, channel, trust)
    if channel == "whatsapp":
        kind = (media_kind or "").lower()
        if kind in _NEVER:
            return Reject(_NEVER[kind])
        rules = _WA_TRUSTED if trust == TRUST_TRUSTED else _WA_UNKNOWN
        rule = rules.get(kind)
        if rule is None:
            return Reject(R_AUDIO if kind in ("audio", "voice", "ptt") else R_MEDIA_KIND, kind)
        if mime not in rule.mimes:
            return Reject(R_MEDIA_MIME, mime or "none")
        if size > rule.max_bytes:
            return Reject(R_MEDIA_SIZE, f"{size} > {rule.max_bytes}")
        if trust == TRUST_TRUSTED and mode_trusted == MODE_AV_ONLY:
            return Plan(MODE_AV_ONLY, ALL_KINDS, _wa_limits(base), channel, trust)
        lim = _wa_limits(base)
        return Plan(MODE_SANDBOX, _WA_UNKNOWN_KINDS if trust == TRUST_UNKNOWN else ALL_KINDS, lim, channel, trust)
    if channel == CHANNEL_MAIL_INDEX:
        # Text of an inbound attachment for the owner's own search index. Whoever sent it, it is a stranger's file: always
        # the sandbox (never av_only, whatever `trust` says), the antivirus first, Office allowed and nothing else new.
        lim = dataclasses.replace(base, allow_office=True, max_text_chars=INDEX_TEXT_CHARS)
        return Plan(MODE_SANDBOX, ALL_KINDS | OFFICE_KINDS, lim, channel, TRUST_UNKNOWN)
    if channel == "share":
        return Plan(MODE_AV_ONLY, ALL_KINDS, dataclasses.replace(base, max_bytes=base.share_max_bytes), channel,
                    TRUST_TRUSTED)
    return Reject(R_CHANNEL, channel[:20])


def describe() -> Tuple[str, ...]:
    """Used by the docs test: the media kinds each channel knows."""
    return tuple(sorted(set(_WA_UNKNOWN) | set(_WA_TRUSTED) | set(_NEVER)))
