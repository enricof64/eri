# SPDX-License-Identifier: MPL-2.0
"""Per-channel / per-trust policy of the attachment gate (mail, WhatsApp) and the media gate."""
import io

import pytest

from brain_core.attachments import channels as ch
from brain_core.attachments.clamd import AvResult
from brain_core.attachments.inprocess import InProcessRunner
from brain_core.attachments.pipeline import Pipeline
from brain_core.attachments.policy import Limits, Reject
from brain_core.attachments.store import Store

pytest.importorskip("PIL")
pytest.importorskip("yaml")
from PIL import Image  # noqa: E402

EICAR = (b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS" + b"-TEST-FILE!$H+H*")


def jpeg() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (16, 16), (9, 9, 9)).save(b, "JPEG")
    return b.getvalue()


class Av:
    def __init__(self, status="clean"):
        self.status, self.calls = status, 0

    def scan(self, data):
        self.calls += 1
        if EICAR in data:
            return AvResult("infected", "Eicar-Test-Signature")
        return AvResult(self.status)


class Rn:
    def __init__(self):
        self.calls, self.seen = 0, []
        self.inner = InProcessRunner()

    def run(self, name, data, limits=None):
        self.calls += 1
        self.seen.append(limits)
        return self.inner.run(name, data, limits)


def pl(tmp_path, mode="av_only"):
    av, rn = Av(), Rn()
    return Pipeline(Store(str(tmp_path)), av, rn, Limits(), trusted_mode=mode), av, rn


# plan() -------------------------------------------------------------------

def test_mail_strangers_are_sandboxed_and_trusted_are_av_only_by_default():
    assert ch.plan("mail", "unknown").mode == "sandbox"
    assert ch.plan("mail", "trusted").mode == "av_only"
    assert ch.plan("mail", "trusted", mode_trusted="sandbox").mode == "sandbox"
    assert ch.plan("mail", "whatever").trust == "unknown"          # an unknown trust label is a stranger


def test_trusted_mode_config_never_disables_the_antivirus():
    assert ch.trusted_mode({}) == "av_only"
    assert ch.trusted_mode({"ATTACH_TRUSTED_MODE": "sandbox"}) == "sandbox"
    for bad in ("none", "off", "skip", "", "AV_OFF"):
        assert ch.trusted_mode({"ATTACH_TRUSTED_MODE": bad}) == "av_only"


@pytest.mark.parametrize("kind,mime,size,reason", [
    ("audio", "audio/ogg", 100, "audio_not_supported"),
    ("voice", "audio/ogg", 100, "audio_not_supported"),
    ("video", "video/mp4", 100, "video_not_supported"),
    ("contact", "text/x-vcard", 100, "unsupported_media_kind"),
    ("document", "application/zip", 100, "media_type_not_allowed"),
    ("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 100, "media_type_not_allowed"),
    ("document", "text/html", 100, "media_type_not_allowed"),
    ("image", "image/svg+xml", 100, "media_type_not_allowed"),
    ("image", "image/gif", 100, "media_type_not_allowed"),
    ("image", "image/jpeg", 6 * 1024 * 1024, "media_too_large"),
    ("sticker", "image/webp", 2 * 1024 * 1024, "media_too_large"),
])
def test_whatsapp_stranger_rejections(kind, mime, size, reason):
    r = ch.plan("whatsapp", "unknown", kind, mime, size)
    assert isinstance(r, Reject) and r.reason == reason


def test_whatsapp_stranger_accepts_images_stickers_pdf_text_with_tight_limits():
    for kind, mime in (("image", "image/jpeg"), ("sticker", "image/webp"), ("document", "application/pdf"),
                       ("document", "text/plain")):
        p = ch.plan("whatsapp", "unknown", kind, mime + "; charset=x", 1000)
        assert p.mode == "sandbox" and p.limits.max_bytes == 5 * 1024 * 1024 and p.limits.max_pdf_pages == 20
        assert p.allowed_kinds == frozenset(("png", "jpeg", "webp", "pdf", "text", "markdown"))
        assert not p.allowed_kinds & {"yaml", "json", "toml", "csv", "code", "gif"}


def test_whatsapp_trusted_voice_notes_are_av_only_and_video_never():
    p = ch.plan("whatsapp", "trusted", "audio", "audio/ogg; codecs=opus", 1000)
    assert p.mode == "av_only"
    assert ch.plan("whatsapp", "trusted", "video", "video/mp4", 1000).reason == "video_not_supported"
    assert ch.plan("whatsapp", "trusted", "audio", "audio/ogg", 20 * 1024 * 1024).reason == "media_too_large"
    assert ch.plan("whatsapp", "trusted", "document", "application/pdf", 10, mode_trusted="sandbox").mode == "sandbox"


def test_unknown_channel_is_refused():
    assert ch.plan("telegram", "trusted").reason == "unknown_channel"


def test_link_previews_are_not_a_feature():
    # nothing in the plan/limits mentions fetching a URL: the sandbox has no network and text is data
    assert "preview" not in " ".join(dir(ch.Plan)).lower()


# pipeline -----------------------------------------------------------------

def test_wa_stranger_image_is_sandboxed_with_wa_limits(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "photo.jpg", jpeg(), sender="+1 555 0100", channel="whatsapp", media_kind="image",
                  mime="image/jpeg")
    assert o.verdict == "delivered" and o.mode == "sandbox" and av.calls == 1 and rn.calls == 1
    assert rn.seen[0].max_text_chars == 8000
    row = p.store.history("alice")[0]
    assert (row["channel"], row["trust"], row["mode"]) == ("whatsapp", "unknown", "sandbox")


def test_wa_stranger_yaml_document_not_allowed_for_whatsapp(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "x.yaml", b"a: 1", channel="whatsapp", media_kind="document", mime="text/plain")
    assert o.verdict == "rejected" and o.reason == "kind_not_allowed_here" and av.calls == 0 and rn.calls == 0
    # the same file by mail is fine
    assert p.process("alice", "x.yaml", b"a: 1").verdict == "delivered"


def test_wa_stranger_audio_video_rejected_before_anything_is_read(tmp_path):
    p, av, rn = pl(tmp_path)
    for kind, mime, why in (("audio", "audio/ogg", "audio_not_supported"), ("video", "video/mp4", "video_not_supported")):
        o = p.process("alice", "v.bin", b"OggS" + b"\0" * 20, channel="whatsapp", media_kind=kind, mime=mime)
        assert o.verdict == "rejected" and o.reason == why
    assert av.calls == 0 and rn.calls == 0


def test_wa_stranger_eicar_blocked(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "n.txt", EICAR, channel="whatsapp", media_kind="document", mime="text/plain")
    assert o.verdict == "blocked" and o.reason == "malware" and rn.calls == 0


def test_trusted_is_av_only_never_opened(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "voice.ogg", b"OggS" + b"\0" * 30, channel="whatsapp", trust="trusted",
                  media_kind="audio", mime="audio/ogg")
    assert o.verdict == "delivered" and o.mode == "av_only" and o.reason == "av_only"
    assert av.calls == 1 and rn.calls == 0 and o.text == ""
    row = p.store.history("alice")[0]
    assert (row["trust"], row["mode"], row["sandbox_status"], row["av_status"]) == ("trusted", "av_only",
                                                                                  "skipped_trusted", "clean")


def test_trusted_still_gets_the_antivirus_and_fails_closed(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "n.txt", EICAR, trust="trusted")
    assert o.verdict == "blocked" and o.reason == "malware"
    p2 = Pipeline(Store(str(tmp_path / "b")), Av("error"), Rn())
    o = p2.process("alice", "n.txt", b"hello", trust="trusted")
    assert o.verdict == "blocked" and o.reason == "av_unavailable"


def test_trusted_names_and_size_are_still_checked(tmp_path):
    p, av, rn = pl(tmp_path)
    assert p.process("alice", "../x.txt", b"hello", trust="trusted").reason == "path_traversal"
    assert p.process("alice", "n.txt", b"x" * (Limits().max_bytes + 1), trust="trusted").reason == "too_large"
    assert av.calls == 0


def test_trusted_in_sandbox_mode_is_opened_like_a_stranger(tmp_path):
    p, av, rn = pl(tmp_path, mode="sandbox")
    o = p.process("alice", "n.txt", b"hello", trust="trusted")
    assert o.verdict == "delivered" and o.mode == "sandbox" and rn.calls == 1 and "hello" in o.text


# share channel (outbound: the owner's own files, scanned before a public link) -----------------------------

def test_share_is_av_only_whatever_the_trust_label_and_the_mode():
    for trust in ("unknown", "trusted", "junk"):
        for mode in ("av_only", "sandbox"):
            p = ch.plan("share", trust, mode_trusted=mode)
            assert p.mode == "av_only" and p.channel == "share"


def test_share_size_cap_is_its_own_and_other_channels_keep_theirs():
    base = Limits()
    assert ch.plan("share", "trusted", base=base).limits.max_bytes == 2000 * 1024**2
    assert ch.plan("mail", "trusted", base=base).limits.max_bytes == base.max_bytes == 10 * 1024 * 1024
    assert ch.max_bytes_for("share", base) == 2000 * 1024**2
    assert ch.max_bytes_for("mail", base) == ch.max_bytes_for("whatsapp", base) == base.max_bytes
    assert Limits.from_env({"ATTACH_SHARE_MAX_BYTES": "200000000"}).share_max_bytes == 200_000_000
    assert Limits.from_env({}).share_max_bytes == 2000 * 1024**2
    # `ATTACH_MAXSCAN_BYTES` is the documented name and wins; the old name still works
    assert Limits.from_env({"ATTACH_MAXSCAN_BYTES": "5000", "ATTACH_SHARE_MAX_BYTES": "200000000"}).share_max_bytes == 5000


@pytest.mark.parametrize("name,data", [
    ("photo.heic", b"\x00\x00\x00\x18ftypheic" + b"0" * 64), ("dossier.pdf", b"%PDF-1.7 x"),
    ("contract.docx", b"PK\x03\x04" + b"0" * 64), ("sheet.xlsx", b"PK\x03\x04" + b"0" * 64),
    ("call.m4a", b"\x00\x00\x00\x20ftypM4A " + b"0" * 64), ("clip.mov", b"\x00\x00\x00\x14ftypqt  " + b"0" * 64),
    ("notes.txt", b"hello"),
])
def test_share_delivers_clean_files_of_any_type_without_opening_them(tmp_path, name, data):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", name, data, channel="share", trust="trusted")
    assert o.verdict == "delivered" and o.reason == "av_only" and o.mode == "av_only"
    assert av.calls == 1 and rn.calls == 0


def test_share_allows_big_files_up_to_its_cap_only(tmp_path):
    p, av, rn = pl(tmp_path)
    assert p.process("alice", "a.bin", b"x" * (11 * 1024 * 1024), channel="share").verdict == "delivered"
    over = Pipeline(Store(str(tmp_path)), av, rn, Limits(share_max_bytes=1000), trusted_mode="av_only")
    assert over.process("alice", "a.bin", b"x" * 1001, channel="share").reason == "too_large"
    assert p.process("alice", "a.bin", b"x" * (11 * 1024 * 1024), channel="mail", trust="trusted").reason == "too_large"


def test_share_still_runs_the_antivirus_and_fails_closed(tmp_path):
    p, av, rn = pl(tmp_path)
    o = p.process("alice", "a.pdf", b"%PDF " + EICAR, channel="share")
    assert o.verdict == "blocked" and o.reason == "malware"
    p2 = Pipeline(Store(str(tmp_path)), Av("error"), Rn(), Limits())
    o = p2.process("alice", "a.pdf", b"%PDF-1", channel="share")
    assert o.verdict == "blocked" and o.reason == "av_unavailable"


def test_share_names_are_still_checked(tmp_path):
    p, av, rn = pl(tmp_path)
    assert p.process("alice", "../x.pdf", b"x", channel="share").reason == "path_traversal"
    assert av.calls == 0


def test_trusted_whatsapp_media_is_type_checked_by_content_even_in_av_only(tmp_path):
    """The declared mime of chat media is the sender's word: an executable never passes as a PDF."""
    p, _, rn = pl(tmp_path)
    o = p.process("alice", "doc.pdf", b"MZ" + b"\0" * 60, sender="x", source="whatsapp", channel="whatsapp",
                  trust="trusted", media_kind="document", mime="application/pdf")
    assert o.verdict == "rejected" and rn.calls == 0
    o = p.process("alice", "n.txt", b"plain note", sender="x", source="whatsapp", channel="whatsapp",
                  trust="trusted", media_kind="document", mime="text/plain")
    assert o.verdict == "delivered" and o.mode == "av_only"
