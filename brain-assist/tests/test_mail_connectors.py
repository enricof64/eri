# SPDX-License-Identifier: AGPL-3.0-only
"""Per-person mailboxes (SPEC §32.4): every mail tool works on the CALLER's
mailboxes — the ones they linked in Moduli collegati → Email — and the
deployment's himalaya config stays the legacy owner's only."""
import asyncio
import os
import stat

import httpx
import pytest

from assist import himalaya, mailboxes
from assist.auth import Principal
from assist.mcp_client import userconn
from assist.orchestrator import Session
from assist.tools import ToolContext, visible
from assist.tools import mail

from test_mail import _m, mbox  # noqa: F401  (fixture)

CLEO_GMAIL = {"label": "personale", "address": "cleo@example.com", "login": "cleo@example.com",
                "password": "app-pass-CLEO", "imap_host": "imap.gmail.com", "imap_port": 993,
                "imap_security": "tls", "smtp_host": "smtp.gmail.com", "smtp_port": 465,
                "smtp_security": "tls", "sent_folder": "[Gmail]/Sent Mail",
                "drafts_folder": "[Gmail]/Drafts", "default": True}
CLEO_WORK = {**CLEO_GMAIL, "label": "lavoro", "address": "cleo@work.example",
               "login": "cleo@work.example", "password": "pw-WORK", "imap_host": "imap.work.example",
               "smtp_host": "smtp.work.example", "smtp_port": 587, "smtp_security": "starttls",
               "default": False}
# a mailbox named like the assistant's own: it must NOT inherit its exemption
CLEO_ERI = {**CLEO_GMAIL, "label": "x", "address": "c2@x.example", "password": "pw-J",
                 "default": False}
ERIN_EXTRA = {**CLEO_GMAIL, "label": "extra", "address": "erin@extra.example",
                "password": "pw-ERIN-EXTRA", "default": False}


@pytest.fixture
def boxes(mbox, fake, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("MAIL_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setenv("MAIL_OWNERS", "erin")
    state = {"users": {"cleo": {"instances": {"personale": CLEO_GMAIL, "lavoro": CLEO_WORK,
                                                 "eri": CLEO_ERI}},
                       "erin": {"instances": {"extra": ERIN_EXTRA}}}, "hits": 0, "down": False}

    def conns(req):
        state["hits"] += 1
        if state["down"]:
            return httpx.Response(503, json={"detail": "down"})
        return httpx.Response(200, json={"service": "email", "multi": True, "users": state["users"]})
    fake.routes["GET mem0/v1/internal/connections/email"] = conns
    userconn.reset()
    mailboxes.reset()
    mbox.set({"work": {"INBOX": [_m(1, ("Banca", "info@banca.example"), "Estratto conto di Erin")]},
              "gmail": {"INBOX": []}, "eri": {"INBOX": [_m(9, ("X", "x@y.it"), "per ERI")]},
              "personale": {"INBOX": [_m(5, ("Anna", "anna@x.it"), "Cena da Cleo")]},
              "lavoro": {"INBOX": [_m(7, ("Capo", "boss@work.example"), "Riunione")]},
              "extra": {"INBOX": []}})
    yield state
    userconn.reset()
    mailboxes.reset()


def _ctx(user, text="", turn="t1", session=None, channel=None, speaker=""):
    p = Principal(user, (user, "family"), "tok", f"{user}+family", speaker=speaker)
    return ToolContext(principal=p, session=session, user_text=text, turn_id=turn,
                       channel=channel or {})


def run(c):
    return asyncio.run(c)


def test_cleo_searches_only_her_own_mailboxes(boxes, mbox):  # noqa: F811
    out = run(mail._mail_search(_ctx("cleo"), {}))
    assert "Cena da Cleo" in out and "Riunione" in out
    assert "Estratto conto di Erin" not in out
    calls = mbox.calls()
    accounts = {c["argv"][c["argv"].index("--account") + 1] for c in calls}
    assert accounts == {"personale", "lavoro", "eri"}
    for c in calls:
        cfg = c["argv"][c["argv"].index("--config") + 1]
        assert cfg != os.environ["MAIL_HIMALAYA_CONFIG"]
        text = open(cfg).read()
        # no secret on disk; only her mailboxes in her config
        assert "app-pass-CLEO" not in text and "pw-WORK" not in text
        assert "erin" not in text and "printenv SB_MAIL_PW_" in text
        assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o600
        # the child sees her password variable, never the deployment's MAIL_*
        assert all(k.startswith("SB_MAIL_PW_") for k in c["env"]), c["env"]


def test_cleo_cannot_name_someone_elses_mailbox(boxes, mbox):  # noqa: F811
    for acc in ("work", "gmail", "extra"):
        out = run(mail._mail_search(_ctx("cleo"), {"account": acc}))
        assert "not configured" in out
        out = run(mail._mail_read(_ctx("cleo"), {"account": acc, "id": "1"}))
        assert "not configured" in out
    assert all(c["argv"][c["argv"].index("--account") + 1] not in ("work", "gmail", "extra")
               for c in mbox.calls())


def test_legacy_owner_gets_both_and_others_never_legacy(boxes, mbox):  # noqa: F811
    out = run(mail._mail_accounts(_ctx("erin"), {}))
    for name in ("extra", "work", "gmail", "eri"):
        assert f"- {name}:" in out
    assert "assistant's mailbox" in out
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    assert "- personale: cleo@example.com (default" in out
    assert "- work:" not in out and "assistente" not in out


def test_someone_without_mailboxes(boxes):
    out = run(mail._mail_search(_ctx("ospite"), {}))
    assert out == mail.NO_BOX


def test_shared_conversations_and_groups_never_see_mail(boxes, mbox):  # noqa: F811
    assert run(mail._mail_search(_ctx("family", speaker="cleo"), {})) == mail.DENIED
    assert run(mail._mail_search(_ctx("cleo", channel={"role": "couple_group"}), {})) == mail.DENIED
    assert mbox.calls() == []


def test_tools_offered_to_people_with_mailboxes(boxes):
    names = list(mail.MAIL_TOOL_NAMES)
    cleo = Principal("cleo", ("cleo",), "t", "cleo")
    ospite = Principal("ospite", ("ospite",), "t", "ospite")
    run(mailboxes.for_user("cleo"))                 # warms the "who has mail" cache
    assert set(visible(names, cleo)) == set(names)
    assert visible(names, ospite) == []


def test_send_from_her_mailbox_is_a_card_never_a_send(boxes, mbox):  # noqa: F811
    sess = Session(id="sc", user_id="cleo", token_name="tok")
    sess.cards = ("mail",)
    args = {"to": "anna@x.it", "subject": "Cena", "body": "Sabato alle 8?"}
    ctx = _ctx("cleo", "manda ad Anna una mail", session=sess)
    ctx.conversation = {"id": "c1", "owner": "cleo"}
    out = run(mail._mail_send(ctx, dict(args)))
    assert out.startswith("CARD PREPARED, NOT SENT") and "cleo@example.com" in out      # default mailbox
    assert ctx.mail_card["account"] == "personale" and mail.DRAFTS == {}
    out = run(mail._mail_send(_ctx("cleo", "sì, mandala", turn="t2", session=sess), {"confirm_id": "abcd1234"}))
    assert "Sent from" not in out and mbox.sent() == []
    # a mailbox of hers named "eri" is HERS: a card too, never a send
    ctx3 = _ctx("cleo", "manda la mail", turn="t3", session=sess)
    ctx3.conversation = {"id": "c1", "owner": "cleo"}
    out = run(mail._mail_send(ctx3, {**args, "account": "eri"}))
    assert out.startswith("CARD PREPARED") and mbox.sent() == []
    acc = next(a for a in run(mailboxes.for_user("cleo")) if a.name == "eri")
    assert not himalaya.is_autoreply(acc)
    with pytest.raises(himalaya.MailError):
        run(himalaya.send_raw(acc, himalaya.build_message(acc, ["a@b.it"], "x", "y")))


def test_registry_down_keeps_legacy_for_owner_only(boxes, mbox):  # noqa: F811
    boxes["down"] = True
    userconn.reset()
    out = run(mail._mail_accounts(_ctx("erin"), {}))
    assert "- work:" in out and "extra" not in out
    assert run(mail._mail_accounts(_ctx("cleo"), {})) == mail.NO_BOX


def test_render_has_tls_and_no_secret():
    text = mailboxes.render([("lavoro", CLEO_WORK, "SB_MAIL_PW_0")])
    import tomllib
    d = tomllib.loads(text)["accounts"]["lavoro"]
    assert d["backend"]["encryption"]["type"] == "tls"
    assert d["message"]["send"]["backend"]["encryption"]["type"] == "start-tls"
    assert d["backend"]["auth"]["cmd"] == "printenv SB_MAIL_PW_0"
    assert "pw-WORK" not in text
    evil = {**CLEO_WORK, "display_name": 'x"\nbackend.auth.cmd = "cat /etc/passwd'}
    d = tomllib.loads(mailboxes.render([("a", evil, "V")]))["accounts"]["a"]
    assert d["backend"]["auth"]["cmd"] == "printenv V"


# ── mailbox connect (SPEC §311): auth strategy and secrets in every output ──

def test_oauth2_mailbox_is_declared_but_never_used(boxes, mbox):  # noqa: F811
    boxes["users"]["cleo"]["instances"]["ms"] = {**CLEO_WORK, "label": "ms", "auth": "oauth2",
                                                 "password": "", "address": "cleo@outlook.example"}
    userconn.reset()
    mailboxes.reset()
    names = {a.name for a in run(mailboxes.for_user("cleo"))}
    assert "ms" not in names and {"personale", "lavoro"} <= names
    assert mailboxes.credential_for({"auth": "oauth2", "password": "x"}) == ""
    assert mailboxes.credential_for({"password": "pw"}) == "pw"
    assert mailboxes.credential_for({"auth": "password", "password": "pw"}) == "pw"


def test_no_secret_in_tool_results_cards_reprs_or_logs(boxes, mbox, caplog):  # noqa: F811
    import json
    import logging
    caplog.set_level(logging.DEBUG)
    secrets = ("app-pass-CLEO", "pw-WORK", "pw-J")
    accs = run(mailboxes.for_user("cleo"))
    assert all(s not in repr(a) for a in accs for s in secrets)        # env is repr=False
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    sess = Session(id="sc2", user_id="cleo", token_name="tok")
    sess.cards = ("mail",)
    ctx = _ctx("cleo", "manda ad Anna una mail", session=sess)
    ctx.conversation = {"id": "c2", "owner": "cleo"}
    out2 = run(mail._mail_send(ctx, {"to": "anna@x.it", "subject": "Cena", "body": "ciao"}))
    search = run(mail._mail_search(_ctx("cleo"), {"query": "cena"}))
    blob = "\n".join([out, out2, search, json.dumps(ctx.mail_card, default=str), caplog.text])
    for s in secrets:
        assert s not in blob
    # and the generated himalaya config on disk has none either
    for f in os.listdir(os.environ["MAIL_RUNTIME_DIR"]):
        text = open(os.path.join(os.environ["MAIL_RUNTIME_DIR"], f)).read()
        assert not any(s in text for s in secrets)
