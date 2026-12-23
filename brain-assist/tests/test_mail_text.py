# SPDX-License-Identifier: MPL-2.0
"""mail_text: unwrapping, trackers, long URLs, pixels, footers, quotes (SPEC §940). Synthetic data only."""
import base64
import re
import time
from urllib.parse import quote

import pytest

from assist import mail_text as mt
from assist.mail_text import clean_mail_text as clean, clean_mail_text_report as report

BLOB = base64.urlsafe_b64encode(bytes(range(256)) * 6).decode()
URL_RE = re.compile(r"https?://[^\s<>\"]+")


def _urls(text):
    return [u for u in URL_RE.findall(text)]


def mib(url, key=BLOB):
    return f"https://acme.mailinblack.com/securelink/?url={url}&key={key}"


def safelinks(url, region="eur01"):
    return f"https://{region}.safelinks.protection.outlook.com/?url={quote(url, safe='')}&data={BLOB}&sdata={BLOB}&reserved=0"


def test_mailinblack_unwrapped():
    out = clean(f"Voir <{mib('http://www.example.fr')}> merci")
    assert "http://www.example.fr" in out and "mailinblack" not in out and BLOB[:20] not in out


@pytest.mark.parametrize("region", ["eur01", "nam02", "gbr01", "apc01"])
def test_safelinks_all_regions(region):
    out = clean(f"Cliquez ici {safelinks('https://docs.example.com/a/b?x=1', region)} svp")
    assert "https://docs.example.com/a/b?x=1" in out and "safelinks" not in out


def test_proofpoint_v3_plain_and_star_escapes():
    plain = "https://urldefense.com/v3/__https://real.example.com/path__;!!AbCdEf$"
    assert "https://real.example.com/path" in clean(f"see {plain}")
    # a '*' stands for a replaced char listed in the base64 table after ';'
    table = base64.urlsafe_b64encode(b"~").decode().rstrip("=")
    star = f"https://urldefense.com/v3/__https://real.example.com/*user/x__;{table}!!Tok$"
    assert "https://real.example.com/~user/x" in clean(star)


def test_proofpoint_v2_and_v1():
    u = "https://urldefense.proofpoint.com/v2/url?u=https-3A__real.example.com_a-5Fb&d=DwMFaQ&c=xyz"
    assert "https://real.example.com/a_b" in clean(u)
    v1 = "https://urldefense.proofpoint.com/v1/url?u=http://real.example.com/p%3Fq%3D1&k=abc%3D%3D%0A"
    assert "http://real.example.com/p?q=1" in clean(v1)


def test_google_barracuda_generic():
    g = "https://www.google.com/url?q=https%3A%2F%2Freal.example.com%2Fx&sa=D&usg=AOvVaw"
    assert "https://real.example.com/x" in clean(g) and "google" not in clean(g)
    b = f"https://linkprotect.cudasvc.com/url?a={quote('https://real.example.com/b', safe='')}&c=E,1,{BLOB[:50]}"
    assert "https://real.example.com/b" in clean(b)
    r = f"https://news.example.net/redirect?url={quote('https://real.example.com/c', safe='')}&id=77"
    assert clean(r) == "https://real.example.com/c"


def test_non_wrapper_with_url_param_untouched():
    u = "https://validator.example.com/check?url=https://other.example.org"
    assert clean(u) == u


def test_mimecast_opaque_becomes_marker():
    out = clean("lien https://protect-eu.mimecast.com/s/AbCdEfGh123?domain=example.org fin")
    assert "mimecast" not in out.split("[link:")[0] and "[link:" in out
    assert not _urls(out)


def test_nested_wrappers():
    inner = safelinks("https://real.example.com/deep")
    out = clean(f"x {mib(quote(inner, safe=''))}")
    assert "https://real.example.com/deep" in out and "safelinks" not in out and "mailinblack" not in out


def test_broken_or_truncated_blob_never_kept():
    cut = f"https://acme.mailinblack.com/securelink/?url=http%3A%2F%2Fwww.exa"        # no key: truncated
    out = clean(f"avant {cut} apres")
    assert "[link: acme.mailinblack.com]" in out and "www.exa" not in out
    junk = "https://eur01.safelinks.protection.outlook.com/?url=javascript%3Aalert(1)&data=" + BLOB
    out = clean(junk)
    assert out.startswith("[link:") and not _urls(out)


def test_non_http_schemes():
    assert "mailto:anna@example.com" in clean("ecrire a mailto:anna@example.com merci")
    html = '<p><a href="javascript:alert(1)">Cliquez</a> et <a href="mailto:bob@example.com">Bob</a></p>'
    out = clean("", html)
    assert "javascript" not in out and "Cliquez" in out and "bob@example.com" in out
    assert "ftp://files.example.com/a" in clean("ftp://files.example.com/a")


def test_idn_and_punycode():
    assert clean("https://xn--bcher-kva.example/livre") == "https://xn--bcher-kva.example/livre"
    assert "bücher.example" in clean("https://bücher.example/livre")
    long = "https://xn--bcher-kva.example/" + "a" * 300
    assert clean(long).startswith("[link: xn--bcher-kva.example]")


def test_tracking_params_stripped_and_real_params_kept():
    out = clean("https://shop.example.com/p?id=7&utm_source=nl&utm_campaign=x&fbclid=zz&color=red")
    assert out == "https://shop.example.com/p?id=7&color=red"
    assert clean("https://shop.example.com/p?utm_source=a") == "https://shop.example.com/p"


def test_long_url_never_inline():
    long = "https://files.example.com/download/" + "x" * 400 + "?id=3"
    out = clean(f"Le document {long} est joint")
    assert "files.example.com" in out and not any(len(u) > mt.MAX_URL for u in _urls(out))
    assert clean(long) == "[link: files.example.com]"


def test_autolink_after_word_becomes_word_and_domain():
    long = "https://track.example.com/c/" + "z" * 300
    assert clean(f"Consulter la facture <{long}>") == "Consulter la facture (track.example.com/…)"
    assert clean("Facture <https://www.example.com/f/12>") == "Facture <https://www.example.com/f/12>"


def test_markdown_links():
    long = "https://track.example.com/c/" + "z" * 300
    assert clean(f"[Ma facture]({long}) ok") == "[Ma facture — track.example.com] ok"
    assert clean("[Site](https://www.example.com/a_(b))") == "[Site](https://www.example.com/a_(b))"


def test_html_anchor_and_pixels():
    html = (f'<html><body><p>Bonjour <b>Anna</b>,</p><p>Voir <a href="{mib("http://www.example.fr")}">le dossier</a>.'
            '</p><img src="https://t.example.com/open.gif?u=1" width="1" height="1">'
            '<img src="https://cdn.example.com/logo.png"><script>var x="http://evil.example.com"</script>'
            '<p><a href="http://www.example.fr">www.example.fr</a></p></body></html>')
    out = clean(None, html)
    assert "Bonjour Anna," in out and "le dossier (http://www.example.fr)" in out
    assert "open.gif" not in out and "logo.png" not in out and "evil" not in out
    assert out.count("www.example.fr") == 2          # the second anchor is not duplicated as "x (x)"


def test_html_detected_in_plain_body():
    out = clean('<div>Salut<br>vous <a href="https://www.example.com/x">ici</a></div>')
    assert out == "Salut\nvous ici (https://www.example.com/x)"


def test_placeholders_and_bold_markers():
    text = "[image: Logo Example]\n*Rappel* : reunion a 10h [cid:image001.png@01D9.ABC] merci\n![x](https://a.example.com/p.png)\n2*3*4 = 24"
    out = clean(text)
    assert "[image" not in out and "cid:" not in out and "![" not in out
    assert "Rappel : reunion a 10h merci" in out and "2*3*4" in out


def test_image_urls_dropped():
    assert clean("Logo <https://cdn.example.com/logo.png>\nSuite") == "Logo\nSuite"


def test_blank_lines_collapsed():
    assert clean("a\n\n\n\n\nb   \n") == "a\n\nb"


def test_keeps_names_dates_phones_addresses():
    t = "Anna Rossi, le 12/03/2026, tel +33 1 23 45 67 89, 4 rue des Lilas 75000 Paris, anna@example.com"
    assert clean(t) == t


FOOT = ("Merci de votre confiance.\n\nPour vous desinscrire cliquez ici: https://news.example.com/u/" + "k" * 300)


def test_footer_removed_only_when_clearly_boilerplate():
    out = clean("Bonjour,\n\nRdv jeudi.\n\n" + FOOT)
    assert out.endswith(mt.FOOTER_NOTE) and "Rdv jeudi" in out and "desinscrire" not in out
    # personal sentence mentioning unsubscribing, no link: kept
    t = "Salut,\n\nJe me suis desinscrit de la liste hier, tu peux verifier ?"
    assert clean(t) == t
    # unsubscribe phrase in the middle: kept
    mid = "Pour vous desinscrire https://n.example.com/u\n\nVoici le contrat.\n\nCordialement"
    assert "desinscrire" in clean(mid)


def test_collapse_quotes_fr_en_it():
    fr = "Ok pour moi.\n\nLe lun. 3 mars 2025 à 10:00, Paul Martin <paul@example.com> a écrit :\n> Bonjour\n> suite\n>> encore\n> fin\n\nMerci"
    en = "Fine.\n\nOn Mon, Mar 3, 2025 at 10:00 AM Jane Roe <jane@example.com> wrote:\n> Hello\n> there\n\nBye"
    it = "Va bene.\n\nIl giorno lun 3 mar 2025 alle ore 10:00 Luca Verdi <luca@example.com>\nha scritto:\n> Ciao\n> a presto\n"
    assert clean(fr, collapse_quotes=True) == "Ok pour moi.\n\n[quoted text omitted: 5 lines]\n\nMerci"
    assert clean(en, collapse_quotes=True) == "Fine.\n\n[quoted text omitted: 3 lines]\n\nBye"
    assert clean(it, collapse_quotes=True).endswith("[quoted text omitted: 4 lines]")
    assert "> Bonjour" in clean(fr)                                    # default off
    short = "a\n> b\nc"
    assert clean(short, collapse_quotes=True) == short                 # one stray quoted line: kept


def test_idempotent():
    samples = [
        f"Voir <{mib('http://www.example.fr')}> et {safelinks('https://x.example.com/' + 'q' * 200)}",
        FOOT, "[Ma facture](https://track.example.com/" + "z" * 300 + ")",
        "x <https://track.example.com/c/" + "z" * 300 + ">", "*a* [image: b] https://a.example.com/p?utm_x=1",
        "On Mon, X wrote:\n> a\n> b\n> c", "https://urldefense.com/v3/__https://real.example.com/p__;!!T$",
        '<p>hi <a href="https://t.example.com/' + 'a' * 300 + '">go</a></p>',
    ]
    for s in samples:
        for q in (False, True):
            once = clean(s, collapse_quotes=q)
            assert clean(once, collapse_quotes=q) == once, s[:60]


@pytest.mark.parametrize("blob", [
    "https://a.example.com/" + "A" * 1_000_000,
    "https://acme.mailinblack.com/securelink/?url=" + "%41" * 300_000 + "&key=" + "B" * 600_000,
    "[" * 500_000, "<" * 500_000, "(" * 300_000 + "https://" * 40_000, "*a" * 300_000,
    "\n> " * 200_000, "https://" + "a." * 300_000,
])
def test_no_catastrophic_backtracking(blob):
    t = time.perf_counter()
    out = clean(blob, collapse_quotes=True)
    assert time.perf_counter() - t < 5
    assert not any(len(u) > mt.MAX_URL for u in _urls(out))


def test_no_output_line_has_long_url():
    docs = [mib("http://www.example.fr"), safelinks("https://x.example.com/" + "p" * 500),
            "https://t.example.com/" + "q" * 900, "<https://t.example.com/" + "r" * 900 + ">",
            "[a](https://t.example.com/" + "s" * 900 + ")", "https://u.example.com/?a=" + "t" * 500 + "&utm_x=1"]
    for d in docs:
        for line in clean("intro " + d + "\nfin").split("\n"):
            assert all(len(u) <= mt.MAX_URL for u in _urls(line)), line


def test_report_lists_changes():
    r = report(f"a {mib('http://www.example.fr')} b https://t.example.com/{'z' * 300} <https://cdn.example.com/x.png>")
    kinds = [c.kind for c in r.links]
    assert "unwrapped" in kinds and "shortened" in kinds and "dropped" in kinds
    assert all(len(c.original) <= 200 for c in r.links)


def test_env_switch_and_raw(monkeypatch):
    from assist import himalaya  # noqa: F401
    body = f"voir <{mib('http://www.example.fr')}>"
    monkeypatch.delenv("MAIL_TEXT_CLEAN", raising=False)
    assert "key=" not in mt.body_text(body) and "key=" in mt.body_text(body, raw=True)
    monkeypatch.setenv("MAIL_TEXT_CLEAN", "off")
    assert "key=" in mt.body_text(body)


def test_clean_links_only_leaves_other_text():
    t = "*bold* stays\nsee https://t.example.com/" + "z" * 300 + "\n\nunsubscribe https://a.example.com/u"
    out = mt.clean_links(t)
    assert "*bold*" in out and "unsubscribe" in out and "z" * 50 not in out


def test_message_json_carries_the_sender_date_next_to_the_arrival():
    from assist.mailclient import backend as B, service as V
    e = B.Envelope(id="g:1", thread_id="t", from_name="Anna", from_addr="anna@example.com", subject="s", date="2026-12-23T10:00:00+00:00")
    m = B.Message(e, "hello", None, [], {"date": "Tue, 22 Dec 2026 22:30:00 +0000"})
    out = V._msg_json(m, None, text=False)
    assert out["date"] == "2026-12-23T10:00:00+00:00" and out["sent_at"] == "2026-12-22T22:30:00+00:00"
    assert V._msg_json(B.Message(e, "x", None, [], {}), None, text=False)["sent_at"] is None


def test_an_imap_message_detail_carries_the_arrival_in_date_and_the_header_in_sent_at():
    import asyncio
    from assist.mailclient import service as V
    from assist.mailclient.adapters import imap as I
    from _mailfakes import FakeImap, make_eml
    f = FakeImap()
    f.add("INBOX", 1, make_eml(msgid="<d1@example.com>", date="2026-12-01 10:00:00"), flags=())
    f.arrival[1] = "02-Dec-2026 06:30:00 +0000"                          # held back for a night: arrived 20 hours after it was written
    ad = I.ImapAdapter(I.ImapConfig("imap.example.org", login="x", password="y"), connect=lambda cfg: f)
    first = asyncio.run(ad.list(I.B.Scope(), None, 10)).items[0]
    m = asyncio.run(ad.message(first.id))
    out = V._msg_json(m, None, text=False)
    assert out["date"] == "2026-12-02T06:30:00+00:00" and out["sent_at"] == "2026-12-01T10:00:00+00:00"
    assert first.date == out["date"]                                   # the list and the detail agree
