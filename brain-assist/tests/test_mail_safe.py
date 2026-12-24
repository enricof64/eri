# SPDX-License-Identifier: MPL-2.0
"""Server-side neutralisation of bidi/invisible characters and look-alike sender domains (read path)."""
import pytest

from assist.mailclient import backend as B, sanitize as Z, safe as S, service as V

BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c"
INVIS = "\u200b\u200c\u200d\u2060\u2061\u2064\ufeff\u00ad\U000e0041"


def test_neutralise_removes_bidi_zero_width_and_controls():
    assert S.neutralise("a" + BIDI + "b" + INVIS + "c\x07d\x1b[0m") == "abcd[0m"
    assert S.neutralise("keep\nlines\tand tabs") == "keep\nlines\tand tabs"
    assert S.neutralise("one\ntwo", keep_newlines=False) == "one two"
    assert S.neutralise(None) == ""


def test_rlo_subject_no_longer_reorders():
    # QA web #3: with U+202E in the subject, «evil» read as «live»
    assert S.neutralise("\u202eevil") == "evil"


@pytest.mark.parametrize("addr,sus", [
    ("a@apple.com", False), ("a@bücher.de", False), ("a@пример.рф", False), ("a@例え.jp", False),
    ("a@аррӏе.com", True),            # whole-Cyrillic imitation of a Latin name
    ("a@exаmple.com", True),          # one Cyrillic a among Latin letters: mixed script
    ("a@xn--pple-43d.com", True),     # the punycode form of a look-alike
    ("a@xn--zz--.com", True),         # malformed xn-- label
    ("a@exam\u202eple.com", True),    # an invisible control inside the name
])
def test_domain_view(addr, sus):
    d = S.domain_view(addr)
    assert d["suspicious_domain"] is sus
    assert d["domain"].isascii()
    if sus:
        assert d["display_domain"].isascii()           # a look-alike is shown in its ASCII form
    assert S.domain_view("no address")["domain"] == ""


def _env(**kw):
    return B.Envelope(id="g:1", from_name=kw.pop("name", "Bob"), from_addr=kw.pop("addr", "bob@example.com"), **kw)


class _Box:                                           # `verdict_of` needs a box only for the rules; pass a verdict
    id = "b"
    acc = "a"


def test_env_json_neutralises_every_displayed_field_and_keeps_raw_ids():
    e = _env(name="Bo\u202eb", addr="bob@аррӏе.com", subject="\u202eevil\u200b", snippet="s\u2066x\u2069",
             to=["A\u202e <a@example.com>"], cc=["c@example.com"], message_id="<m\u202e@x>",
             attachments=[B.Attachment(id="1", name="inv\u202egpj.exe", size=1, mime="application/x")])
    j = V.env_json(e, _Box(), verdict=("people", 1.0, "r", 1))
    assert j["subject"] == "evil" and j["snippet"] == "sx"
    assert j["from"]["name"] == "Bob" and j["from"]["suspicious_domain"] is True
    assert j["from"]["display_domain"].startswith("xn--") and j["from"]["domain"].startswith("xn--")
    assert j["to"] == ["A <a@example.com>"]
    assert j["attachments"][0]["name"] == "invgpj.exe"
    assert j["message_id"] == "<m\u202e@x>"           # raw: threading keys are not display


def test_body_and_html_are_neutralised():
    m = B.Message(envelope=_env(), text="hello\u202e world\u200b", html="", headers={}, attachments=[])
    assert V.body_of(m)[0] == "hello world"
    out, _ = Z.sanitize('<p dir="rtl">a\u202eb</p>')
    assert "\u202e" not in out and "dir=" not in out


def test_annotate_flags_senders_of_any_row_and_the_store_rows_keep_their_shape():
    page = {"items": [{"from": {"name": "x", "addr": "a@exаmple.com"}, "match": {"from": {"name": "y", "addr": "b@example.com"}}}]}
    S.annotate(page)
    assert page["items"][0]["from"]["suspicious_domain"] is True
    assert "suspicious_domain" not in page["items"][0]["match"]["from"] or page["items"][0]["match"]["from"]["suspicious_domain"] is False
    row = S.row({"subject": "\u202ex", "from": {"name": "n\u200b", "addr": "a@b.c"}})
    assert row["subject"] == "x" and row["from"] == {"name": "n", "addr": "a@b.c"}      # no extra keys: the golden oracle's shape
