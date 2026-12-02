# SPDX-License-Identifier: AGPL-3.0-only
from brain_core import crm_facts as cf


def test_roundtrip_and_stable_id():
    a = cf.fact_id(7, "Ha un figlio di nome Test.")
    assert a == cf.fact_id(7, "  ha un figlio di nome  test ")
    assert a != cf.fact_id(8, "Ha un figlio di nome Test.")
    body = cf.format_note(a, "Mi ha detto il 2026-11-04 che x", ["salute"], "whatsapp-1:1", "2026-11-04")
    p = cf.parse_note(body)
    assert p["fid"] == a and p["tags"] == ["sensibile", "salute"] and p["date"] == "2026-11-04"
    assert not p["manual"] and cf.is_sensitive(body)


def test_ordinary_note_is_not_sensitive():
    assert cf.parse_note("Piace il caffè") is None and not cf.is_sensitive("Piace il caffè")


def test_html_wrapped_and_broken_header_fail_closed():
    body = "<p>[eri-fact:abcdef012345] #sensibile fonte=a data=b</p><p>x</p>"
    assert cf.is_sensitive(body)
    assert cf.is_sensitive("[eri-fact:zz] testo")           # marker, unreadable header
    assert cf.parse_note("[eri-fact:zz] t")["broken"]


def test_filter_notes():
    s = cf.format_note("aaaaaaaaaaaa", "t", ["legale"], "w", "2026-01-01")
    n = cf.format_note("bbbbbbbbbbbb", "t", [], "w", "2026-01-01")
    notes = [{"id": 1, "body": s}, {"id": 2, "body": n}, {"id": 3, "body": "plain"}]
    assert [x["id"] for x in cf.filter_notes(notes, False)] == [2, 3]
    assert len(cf.filter_notes(notes, True)) == 3


def test_edit_marks_manual_keeps_id_and_untags():
    s = cf.format_note("aaaaaaaaaaaa", "vecchio", ["salute"], "w", "2026-01-01")
    e = cf.edit_note(s, text="nuovo")
    p = cf.parse_note(e)
    assert p["fid"] == "aaaaaaaaaaaa" and p["manual"] and p["text"] == "nuovo" and p["tags"] == ["sensibile", "salute"]
    assert cf.parse_note(cf.edit_note(s, tags=[]))["tags"] == []
    assert cf.edit_note("plain", text="x") == "x"
