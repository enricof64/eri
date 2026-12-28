# SPDX-License-Identifier: MPL-2.0
"""ERI Mail composer: hidden recipients (Bcc) and files the person adds from their device.
Bcc is stored on the card, validated like Cc, and NEVER written into a header the visible recipients get;
uploads are capped while they stream, scanned by the attachment gate, owned by the card and removed with it."""
import email
import json
import os
from email import policy

import pytest

from assist import attachment_gate, mail_attachments, mail_card
from assist.mailclient.compose import _carry_attachments
from conftest import bearer
from test_mail_card import ERIN_BOX, _card, _fields, _wait
from test_mail_card import env as _upstream_env  # noqa: F401  (a fixture, used through `env` below)

PDF = b"%PDF-1.4\n" + b"x" * 200
H = bearer("sbmcp_erin")


@pytest.fixture
def env(request):
    return request.getfixturevalue("_upstream_env")


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")
    seen = []

    def scan(owner, name, data, **kw):
        seen.append((name, kw.get("channel")))
        if b"EICAR" in data:
            return attachment_gate.Verdict("rejected", reason="infected")
        return attachment_gate.Verdict("delivered", mode="av_only")
    monkeypatch.setattr(attachment_gate, "scan", scan)
    return seen


def _msg(raw: str):
    return email.message_from_bytes(raw.encode("utf-8", "surrogateescape"), policy=policy.default)


def _post(client, card, name, data, tok="sbmcp_erin"):
    return client.post(f"/v1/mail/cards/{card['id']}/attachments", headers={**bearer(tok), "X-Filename": name,
                                                                          "Content-Type": "application/octet-stream"}, content=data)


def _send(client, card, **kw):
    return client.post(f"/v1/mail/cards/{card['id']}/send", headers=H,
                       json={"nonce": card["nonce"], "mode": kw.pop("mode", "now"), "account": "",
                             "fields": _fields(card, **kw)})


# ── Bcc ─────────────────────────────────────────────────────────────────────

def test_bcc_is_stored_and_shown_back_to_the_author(client, env):
    card = _card()
    r = _send(client, card, mode="draft", bcc=["Nascosto@example.org"])
    assert r.status_code == 200, r.text
    assert r.json()["card"]["bcc"] == ["Nascosto@example.org"]
    assert client.get(f"/v1/mail/cards/{card['id']}", headers=H).json()["card"]["bcc"] == ["Nascosto@example.org"]


def test_a_hidden_recipient_is_never_in_what_the_visible_ones_get(client, env):
    card = _card()
    assert _send(client, card, cc=["gianna@example.org"], bcc=["nascosto@example.org", "altro@example.org"]).status_code == 200
    _wait(client, card, "sent")
    sends = env.sends()
    assert len(sends) == 3                                         # the visible message, then one private copy per hidden recipient
    main, *copies = [_msg(s["raw"]) for s in sends]
    assert main["Bcc"] is None
    assert "nascosto@example.org" not in sends[0]["raw"] and "altro@example.org" not in sends[0]["raw"]
    assert main["To"] == "mario@example.com" and main["Cc"] == "gianna@example.org"
    assert sorted(c["Bcc"] for c in copies) == ["altro@example.org", "nascosto@example.org"]
    for c, s in zip(copies, sends[1:]):
        assert "mario@example.com" not in s["raw"].split("\n\n")[0] and "gianna@example.org" not in s["raw"].split("\n\n")[0]
        assert c["Message-ID"] == main["Message-ID"]
        assert len([x for x in ("nascosto@example.org", "altro@example.org") if x in s["raw"]]) == 1   # each sees only itself


def test_no_bcc_means_one_message_as_before(client, env):
    card = _card()
    _send(client, card)
    _wait(client, card, "sent")
    assert len(env.sends()) == 1 and _msg(env.sends()[0]["raw"])["Bcc"] is None


def test_an_address_already_in_to_or_cc_is_not_hidden_too(client, env):
    card = _card()
    v = _send(client, card, mode="draft", cc=["gianna@example.org"], bcc=["MARIO@example.com", "gianna@example.org", "x@example.org"]).json()["card"]
    assert v["bcc"] == ["x@example.org"]


@pytest.mark.parametrize("bad", ["not an address", "a@example.org\r\nCc: spy@example.org"])
def test_a_bad_bcc_is_refused(client, env, bad):
    card = _card()
    assert _send(client, card, mode="draft", bcc=[bad]).status_code == 422


def test_the_recipient_cap_counts_the_hidden_ones(client, env):
    card = _card()
    many = [f"p{i}@example.org" for i in range(mail_card.MAX_RECIPIENTS)]
    assert _send(client, card, mode="draft", bcc=many).status_code == 422


def test_the_draft_keeps_the_bcc_for_the_author(client, env):
    card = _card()
    assert _send(client, card, mode="draft", bcc=["nascosto@example.org"]).status_code == 200
    saved = env.saves()
    assert saved and _msg(saved[-1]["raw"])["Bcc"] == "nascosto@example.org"


def test_the_check_route_looks_at_the_hidden_addresses_too(client, env):
    card = _card()
    r = client.post(f"/v1/mail/cards/{card['id']}/check", headers=H, json={"to": [], "cc": [], "bcc": ["sconosciuto@example.net"]})
    assert r.status_code == 200 and [w["address"] for w in r.json()["warnings"]] == ["sconosciuto@example.net"]


# ── uploads ─────────────────────────────────────────────────────────────────

def test_upload_lists_the_file_and_it_is_sent_scanned(client, env, gate):
    card = _card()
    r = _post(client, card, "Relazione%20finale.pdf", PDF)
    assert r.status_code == 200, r.text
    a = r.json()["card"]["attachments"]
    assert a["count"] == 1 and a["files"][0]["name"] == "Relazione finale.pdf" and a["files"][0]["source"] == "upload"
    assert a["files"][0]["size"] == len(PDF) and "data" not in json.dumps(r.json())
    assert _send(client, card).status_code == 200
    _wait(client, card, "sent")
    parsed = _msg(env.sends()[0]["raw"])
    parts = list(parsed.iter_attachments())
    assert [p.get_filename() for p in parts] == ["Relazione finale.pdf"] and parts[0].get_content() == PDF
    assert gate and all(ch == "share" for _n, ch in gate)           # scanned when added and again at dispatch
    assert not os.path.exists(os.path.join(mail_attachments.upload_root(), card["id"]))      # sent: the bytes are gone


def test_the_gate_refusal_is_a_clear_error_and_nothing_is_kept(client, env, gate):
    card = _card()
    r = _post(client, card, "virus.pdf", b"EICAR" + PDF)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_blocked"
    assert "attachments" not in client.get(f"/v1/mail/cards/{card['id']}", headers=H).json()["card"]
    assert not os.path.exists(os.path.join(mail_attachments.upload_root(), card["id"]))


def test_without_a_gate_nothing_is_accepted(client, env, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    monkeypatch.delenv("ATTACH_GATE_TOKEN", raising=False)
    r = _post(client, _card(), "a.pdf", PDF)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_gate"


def test_size_is_capped_while_it_streams_and_in_total(client, env, gate, monkeypatch):
    monkeypatch.setenv("MAIL_ATTACH_MAX_MB", "0.001")               # ~1 KB
    card = _card()
    r = _post(client, card, "big.bin", b"z" * 5000)
    assert r.status_code == 413 and r.json()["error"]["code"] == "mail.attach_size"
    assert _post(client, card, "ok.bin", b"z" * 700).status_code == 200
    r2 = _post(client, card, "more.bin", b"z" * 700)
    assert r2.status_code == 413


def test_count_is_capped(client, env, gate, monkeypatch):
    monkeypatch.setenv("MAIL_ATTACH_MAX_FILES", "2")
    card = _card()
    assert _post(client, card, "a.txt", b"a").status_code == 200 and _post(client, card, "b.txt", b"b").status_code == 200
    r = _post(client, card, "c.txt", b"c")
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_count"


def test_a_file_needs_a_name_and_bytes(client, env, gate):
    card = _card()
    assert client.post(f"/v1/mail/cards/{card['id']}/attachments", headers=H, content=b"abc").status_code == 422
    assert _post(client, card, "empty.txt", b"").status_code == 422


def test_remove_deletes_the_bytes_and_shifts_the_list(client, env, gate):
    card = _card()
    _post(client, card, "a.txt", b"aaa")
    _post(client, card, "b.txt", b"bbb")
    folder = os.path.join(mail_attachments.upload_root(), card["id"])
    assert len(os.listdir(folder)) == 2
    r = client.delete(f"/v1/mail/cards/{card['id']}/attachments/0", headers=H)
    assert r.status_code == 200 and [f["name"] for f in r.json()["card"]["attachments"]["files"]] == ["b.txt"]
    assert len(os.listdir(folder)) == 1
    assert client.delete(f"/v1/mail/cards/{card['id']}/attachments/5", headers=H).status_code == 404


def test_only_the_owner_can_add_or_remove(client, env, gate):
    card = _card()
    assert _post(client, card, "a.txt", b"a", tok="sbmcp_frank").status_code == 404
    _post(client, card, "a.txt", b"a")
    assert client.delete(f"/v1/mail/cards/{card['id']}/attachments/0", headers=bearer("sbmcp_frank")).status_code == 404
    assert _post(client, card, "a.txt", b"a", tok="sbmcp_x_pi").status_code == 403           # an agent's token cannot


def test_a_card_that_is_on_its_way_cannot_change(client, env, gate):
    card = _card()
    _send(client, card)
    assert _post(client, card, "late.txt", b"x").status_code == 409


def test_the_name_cannot_carry_a_path_or_a_header(client, env, gate):
    card = _card()
    r = _post(client, card, "..%2F..%2Fetc%2Fpasswd", b"x")
    assert r.status_code == 200 and r.json()["card"]["attachments"]["files"][0]["name"] == "passwd"
    ref = mail_attachments.load(mail_card._get_row(card["id"], "erin")["attach_json"])[0]["ref"]
    assert os.path.dirname(mail_attachments._upload_path(card["id"], ref)) == os.path.join(mail_attachments.upload_root(), card["id"])
    with pytest.raises(mail_attachments.AttachError):
        mail_attachments._upload_path(card["id"], "../../x")


def test_discard_takes_the_files_along(client, env, gate):
    card = _card()
    _post(client, card, "a.txt", b"aaa")
    folder = os.path.join(mail_attachments.upload_root(), card["id"])
    assert os.path.isdir(folder)
    r = client.post(f"/v1/mail/cards/{card['id']}/discard", headers=H, json={"nonce": card["nonce"]})
    assert r.status_code == 200 and not os.path.exists(folder)


def test_the_sweep_removes_orphans_but_not_live_cards(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_UPLOAD_DIR", str(tmp_path))
    live, dead = "mc_" + "a" * 32, "mc_" + "b" * 32
    for c in (live, dead):
        os.makedirs(tmp_path / c)
        (tmp_path / c / ("c" * 32)).write_bytes(b"x")
    mail_attachments.sweep({live})
    assert (tmp_path / live).exists() and not (tmp_path / dead).exists()


def test_an_upload_the_file_changed_under_us_aborts_the_send(client, env, gate):
    card = _card()
    _post(client, card, "a.txt", b"aaa")
    it = mail_attachments.load(mail_card._get_row(card["id"], "erin")["attach_json"])[0]
    with open(mail_attachments._upload_path(card["id"], it["ref"]), "wb") as fh:
        fh.write(b"tampered!")
    _send(client, card)
    done = _wait(client, card, "failed")
    assert env.sends() == [] and done["attachments"]["files"][0]["problem"] == "changed"


# ── forward with the original's files ───────────────────────────────────────

class _Att:
    def __init__(self, i, name, size):
        self.id, self.name, self.size = i, name, size


class _Msg:
    attachments = [_Att("a1", "contratto.pdf", len(PDF)), _Att("a2", "virus.exe", 9), _Att("a3", "enorme.bin", 10 ** 9)]


@pytest.mark.asyncio
async def test_forward_brings_the_original_files_and_names_what_it_left_out(env, gate, monkeypatch):
    from assist.mailclient import service as V

    async def att_bytes(box, mid, aid, cap):
        return None, {"a1": PDF, "a2": b"EICAR1234"}[aid]
    monkeypatch.setattr(V, "attachment_bytes", att_bytes)
    card = _card()
    shown, skipped = await _carry_attachments("erin", None, "m1", _Msg(), card["id"])
    assert [f["name"] for f in shown["attachments"]["files"]] == ["contratto.pdf"]
    assert skipped == [{"name": "virus.exe", "why": "blocked"}, {"name": "enorme.bin", "why": "limit"}]
