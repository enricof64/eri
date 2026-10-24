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
        assert "non configurata" in out
        out = run(mail._mail_read(_ctx("cleo"), {"account": acc, "id": "1"}))
        assert "non configurata" in out
    assert all(c["argv"][c["argv"].index("--account") + 1] not in ("work", "gmail", "extra")
               for c in mbox.calls())


def test_legacy_owner_gets_both_and_others_never_legacy(boxes, mbox):  # noqa: F811
    out = run(mail._mail_accounts(_ctx("erin"), {}))
    for name in ("extra", "work", "gmail", "eri"):
        assert f"- {name}:" in out
    assert "casella dell'assistente" in out
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    assert "- personale: cleo@example.com (predefinita" in out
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


def test_send_from_her_mailbox_needs_her_confirmation(boxes, mbox):  # noqa: F811
    sess = Session(id="sc", user_id="cleo", token_name="tok")
    args = {"to": "anna@x.it", "subject": "Cena", "body": "Sabato alle 8?"}
    out = run(mail._mail_send(_ctx("cleo", "manda ad Anna una mail", session=sess), dict(args)))
    assert "BOZZA NON INVIATA" in out and "cleo@example.com" in out      # default mailbox
    cid = next(iter(mail.DRAFTS))
    out = run(mail._mail_send(_ctx("cleo", "sì, mandala", turn="t2", session=sess),
                              {"confirm_id": cid}))
    assert out.startswith("Inviata da cleo@example.com")
    s = mbox.sent()
    assert len(s) == 1 and s[0]["account"] == "personale"
    # a mailbox of hers named "eri" never sends without confirmation
    out = run(mail._mail_send(_ctx("cleo", "manda la mail", turn="t3", session=sess),
                              {**args, "account": "eri"}))
    assert "BOZZA NON INVIATA" in out and len(mbox.sent()) == 1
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
