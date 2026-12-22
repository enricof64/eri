# SPDX-License-Identifier: MPL-2.0
"""Orders by e-mail, end to end WITHOUT real mail (SPEC §858): a matrix of invented broker confirmations through the whole intake path
(fake mailbox, fake gate, fake finance, fake approvals) with a rule-based fake model that reads the text that actually reaches the model
(so HTML-only bodies, forwarded chains and attachment text are exercised, not just the validator).

What it pins: parsing of buy/sell/dividend/fee/other-currency orders, what is refused (split, malformed, unknown account), allowlist and
sender authentication, idempotency, per-person routing, that the job itself never writes (dry run only, the write is the executor after
«Approve»), that nothing happens for unknown or spoofed senders, and that the audit rows and logs carry no order data.
All names, tickers, accounts and amounts are invented."""
import json
import logging
import re

import pytest

import test_mail_intake as base
from assist import approvals, job_models, mail_intake as mi, mail_profile_attach as att
from test_mail_intake import AUTH, AUTHSERV, PDF, Scanner, Source, go, run

w = base.w                                                                  # the fixture of the base module (fake mailbox and sinks)

FIELD = re.compile(r"(Type|Symbol|Quantity|Price|Amount|Fee|Currency|Date|Account)\s*:\s*([^\\\n\"<>]+)", re.I)


def rule_model(content):
    """Reads the invented `Key: value` lines of the text the model was given. No guessing: an absent key stays null."""
    text = content if isinstance(content, str) else " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    f = {k.lower(): v.strip() for k, v in FIELD.findall(text)}
    if not f.get("type"):
        return "I am not able to tell, sorry"                       # malformed: not JSON at all
    num = lambda k: float(f[k].replace(",", ".")) if k in f else None  # noqa: E731
    return json.dumps({"kind": "order", "order": {
        "account_hint": f.get("account", ""), "tipo": f["type"].upper(), "data": f.get("date"), "simbolo": f.get("symbol", ""),
        "quantita": num("quantity"), "prezzo": num("price"), "importo": num("amount"), "commissioni": num("fee"),
        "valuta": f.get("currency", "")}})


@pytest.fixture
def m(w, monkeypatch):
    async def chat(job, fallback, messages, max_tokens, timeout=None, tools=None, **kw):
        w.models.append({"messages": messages, "tools": tools})
        return {"message": {"content": rule_model(messages[1]["content"])}}
    monkeypatch.setattr(job_models, "chat", chat)
    return w


BUY = "Examplebroker confirmation\nType: BUY\nSymbol: ABC.PA\nQuantity: 10\nPrice: 400\nFee: 1,5\nCurrency: EUR\nDate: 2026-12-01\nAccount: Broker Main"


def sent_text(w, i=0):
    return w.sent[i].get_content()


def only_dry_runs(w):
    return all(c[1].get("conferma") is False for c in w.fin.calls)


# ── parsing: what becomes a proposal ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,tipo,extra", [
    (BUY, "BUY", {"quantita": 10, "prezzo": 400, "commissioni": 1.5, "valuta": "EUR"}),
    (BUY.replace("BUY", "SELL"), "SELL", {"quantita": 10}),
    ("Type: DIVIDEND\nSymbol: XYZ\nAmount: 12.40\nCurrency: USD\nDate: 2026-11-20\nAccount: Broker Main", "DIVIDEND", {"importo": 12.4, "valuta": "USD"}),
    ("Type: FEE\nAmount: 4.95\nCurrency: CHF\nDate: 2026-11-30\nAccount: Broker Main", "FEE", {"importo": 4.95, "simbolo": ""}),
    (BUY.replace("EUR", "JPY").replace("400", "5800"), "BUY", {"valuta": "JPY", "prezzo": 5800}),
])
def test_orders_become_one_card_and_never_a_write(m, text, tipo, extra):
    m.add(1, body=text)
    go(m)
    assert len(m.ap.proposed) == 1 and only_dry_runs(m)
    person, args, fp = m.ap.proposed[0]
    assert person == "alice" and args["tipo"] == tipo and args["nota"] == mi.NOTE and "conferma" not in args
    assert all(args[k] == v for k, v in extra.items())
    assert "nothing is recorded yet" in sent_text(m)


def test_an_unknown_currency_text_is_dropped_not_passed_on(m):
    m.add(1, body=BUY.replace("EUR", "euros please"))
    go(m)
    assert m.ap.proposed[0][1]["valuta"] == ""


def test_html_only_body_is_read(m):
    html = ("<html><body><table><tr><td>Type: BUY</td></tr><tr><td>Symbol: ABC.PA</td></tr><tr><td>Quantity: 3</td></tr>"
            "<tr><td>Price: 100</td></tr><tr><td>Date: 2026-12-02</td></tr><tr><td>Account: Broker Main</td></tr></table>"
            "<script>Type: SELL</script></body></html>")
    m.add(1, body=html)
    go(m)
    assert m.ap.proposed[0][1]["quantita"] == 3 and m.ap.proposed[0][1]["tipo"] == "BUY"


def test_forwarded_chain_with_quote_markers_is_read(m):
    chain = ("FYI\n\n---------- Forwarded message ---------\nFrom: Examplebroker <noreply@examplebroker.example>\nSubject: Order\n\n"
             + "\n".join("> > " + ln for ln in BUY.splitlines()))
    m.add(1, body=chain)
    go(m)
    assert len(m.ap.proposed) == 1 and m.ap.proposed[0][1]["simbolo"] == "ABC.PA"


def test_order_text_only_inside_a_pdf_attachment(m, monkeypatch):
    class Sc(Scanner):
        def scan(self, owner, name, data, sender, open_in_sandbox):
            o = super().scan(owner, name, data, sender, open_in_sandbox)
            o.text = "<dati_esterni>" + BUY + "</dati_esterni>"
            return o
    monkeypatch.setattr(att, "default_source", lambda: Source({"conf.pdf": PDF}))
    monkeypatch.setattr(att, "default_scanner", lambda: Sc())
    m.add(1, body="see attached", atts=["conf.pdf"])
    go(m)
    assert len(m.ap.proposed) == 1 and m.ap.proposed[0][1]["conto"] == "Broker Main"


# ── what is refused ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,needle", [
    (BUY.replace("BUY", "SPLIT"), "transaction type"),                   # corporate actions are not a transaction type here
    (BUY.replace("Quantity: 10\n", ""), "quantity"),
    (BUY.replace("Date: 2026-12-01", "Date: 2999-01-01"), "date"),
    (BUY.replace("Quantity: 10", "Quantity: -10"), "quantity"),
    (BUY.replace("ABC.PA", "ABC; DROP TABLE"), "symbol"),
])
def test_unusable_orders_ask_and_propose_nothing(m, text, needle):
    m.add(1, body=text)
    go(m)
    assert m.ap.proposed == [] and m.fin.calls == [] and needle in sent_text(m)


def test_account_not_in_the_mail_is_asked_not_guessed(m):
    m.add(1, body=BUY.replace("Account: Broker Main", "Account: Other Broker") + "\nsee the Main account")
    m.models.clear()
    go(m)                                                                    # hint "Other Broker" IS written: accepted, Wealthfolio decides
    m.fin.dry = (False, "error (400): conto Wealthfolio non trovato o ambiguo; conti: PEA")
    m.add(2, body=BUY.replace("Date: 2026-12-01", "Date: 2026-12-02"))
    go(m)
    assert "Which Wealthfolio account" in sent_text(m, 1) and len(m.ap.proposed) == 1


def test_malformed_model_answer_is_answered_once_and_never_retried(m):
    m.add(1, body="Hello, please look at this: nothing structured here")
    go(m)
    n = len(m.models)
    go(m)
    go(m)
    assert len(m.sent) == 1 and "could not read the order" in sent_text(m) and len(m.models) == n
    assert m.ap.proposed == [] and m.fin.calls == []


def test_poison_mails_do_not_starve_the_per_run_cap(m, monkeypatch):
    monkeypatch.setenv("MAIL_INTAKE_MAX_PER_RUN", "2")
    m.add(1, body=BUY)                                                       # the job reads the newest first
    for i in range(2, 5):
        m.add(i, body="garbage with no fields")
    go(m)
    go(m)
    assert len(m.ap.proposed) == 1


def test_oversized_attachment_is_rejected_and_nothing_is_proposed(m, monkeypatch):
    monkeypatch.setattr(att, "default_source", lambda: Source({}))              # the download size cap shows up as «no bytes»
    monkeypatch.setattr(att, "default_scanner", lambda: Scanner())
    m.add(1, body="", atts=["big.pdf"])
    go(m)
    assert m.ap.proposed == [] and m.fin.calls == [] and m.pl.uploads == [] and "Not accepted by the attachment checks" in sent_text(m)


def test_order_hidden_beyond_the_body_cap_is_not_read(m):
    m.add(1, body=("filler " * 1200) + "\n" + BUY)                           # the body is cut at 6000 characters
    go(m)
    assert m.ap.proposed == [] and m.fin.calls == []


# ── allowlist and spoofing ─────────────────────────────────────────────────────────────────────────────────────────
def test_the_broker_itself_is_a_stranger(m):
    m.add(1, frm="orders@examplebroker.example", body=BUY, ar=AUTH.replace("alice.example", "examplebroker.example"))
    go(m)
    assert m.fin.calls == [] and m.ap.proposed == [] and m.pl.uploads == [] and m.secretary == ["1"]


def test_unknown_sender_posing_as_the_owner_in_the_display_name(m):
    m.mails.clear()
    m.add(1, frm="mallory@evil.example", body=BUY, ar=AUTH.replace("alice.example", "evil.example"))
    m.mails[0][1].headers["from"] = "alice@alice.example <mallory@evil.example>"
    go(m)
    assert m.fin.calls == [] and m.ap.proposed == [] and m.models == []


def test_owner_address_with_failed_authentication_is_dropped_silently(m):
    m.add(1, body=BUY, ar=f"{AUTHSERV}; spf=fail smtp.mailfrom=alice.example; dkim=none; dmarc=fail")
    go(m)
    assert m.fin.calls == [] and m.ap.proposed == [] and m.sent == [] and m.models == [] and m.secretary == []


def test_envelope_and_from_header_must_agree(m):
    m.add(1, body=BUY)
    m.mails[0][0].from_addr = "someone-else@evil.example"
    go(m)
    assert m.fin.calls == [] and m.ap.proposed == [] and m.models == []


def test_nothing_is_written_when_intake_is_off_or_dry(m, monkeypatch):
    m.add(1, body=BUY)
    monkeypatch.setenv("MAIL_INTAKE_MODE", "dry_run")
    r = go(m)
    assert m.ap.proposed == [] and m.sent == [] and r["items"][0].get("would_propose")
    assert only_dry_runs(m)


# ── idempotency and routing ────────────────────────────────────────────────────────────────────────────────────────
def test_same_order_forwarded_twice_is_proposed_once(m):
    m.add(1, body=BUY)
    m.add(2, body="Fwd: " + BUY)
    go(m)
    go(m)
    assert len(m.ap.proposed) == 1 and "duplicate" in sent_text(m, 1)


def test_two_different_orders_with_the_same_total_are_two_proposals(m):
    m.add(1, body=BUY)
    m.add(2, body=BUY.replace("Quantity: 10", "Quantity: 20").replace("Price: 400", "Price: 200"))
    go(m)
    assert len(m.ap.proposed) == 2


def test_forward_again_after_the_card_lapsed_is_proposed_again(m, monkeypatch):
    m.add(1, body=BUY)
    go(m)
    st = json.load(open(mi.cfg()["state"]))
    for k in st["proposals"]:
        st["proposals"][k]["ts"] -= approvals.ttl_s() + 60                   # the card expired unanswered
    json.dump(st, open(mi.cfg()["state"], "w"))
    m.add(2, body=BUY)
    go(m)
    assert len(m.ap.proposed) == 2


def test_an_order_already_recorded_is_stopped_by_wealthfolio_even_after_the_window(m):
    m.add(1, body=BUY)
    go(m)
    st = json.load(open(mi.cfg()["state"]))
    for k in st["proposals"]:
        st["proposals"][k]["ts"] -= approvals.ttl_s() + 60
    json.dump(st, open(mi.cfg()["state"], "w"))
    m.fin.dry = (True, "NON registrata: sembra un DOPPIONE di un'operazione già presente (x).")
    m.add(2, body=BUY)
    go(m)
    assert len(m.ap.proposed) == 1 and "duplicate" in sent_text(m, 1)


def test_same_order_from_two_owners_is_two_proposals_each_on_their_own_connector(m):
    m.add(1, body=BUY)
    m.add(2, frm="bob@bob.example", body=BUY, ar=AUTH.replace("alice.example", "bob.example"))
    go(m)
    assert sorted(p[0] for p in m.ap.proposed) == ["alice", "bob"] and sorted(c[0] for c in m.fin.calls) == ["alice", "bob"]
    assert sorted(str(x["To"]) for x in m.sent) == ["alice@alice.example", "bob@bob.example"]


def test_second_address_of_the_same_owner_routes_to_the_same_person(m):
    m.add(1, frm="alice2@alice.example", body=BUY)
    go(m)
    assert m.ap.proposed[0][0] == "alice"


def test_the_approved_card_writes_once_after_a_fresh_dry_run(m, monkeypatch):
    m.add(1, body=BUY)
    go(m)
    person, args, fp = m.ap.proposed[0]
    assert m.fin.calls and only_dry_runs(m)                                  # until now: the job has written nothing
    monkeypatch.setattr(mi, "_finance", m.fin)
    pl = {"person": person, "server_id": "s", "tool": mi.TOOL, "args": args, "fp": fp}
    ok, _, _ = run(mi.execute_approved({"owner": person, "label": "Record", "payload": json.dumps(pl)}))
    assert ok and [c[1].get("conferma") for c in m.fin.calls[-2:]] == [False, None]


# ── audit and logs carry no order data ─────────────────────────────────────────────────────────────────────────────
def test_audit_rows_and_logs_hold_no_order_data(m, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    secret_order = BUY.replace("ABC.PA", "QZX.PA").replace("Price: 400", "Price: 437.25").replace("Broker Main", "Zeta Ledger 7")
    m.add(1, body=secret_order)
    m.add(2, frm="mallory@evil.example", body=secret_order, ar=None)
    go(m)
    blob = (tmp_path / "audit.jsonl").read_text() + "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("QZX.PA", "Zeta Ledger 7", "alice@alice.example", "mallory@evil.example", "437.25", "Examplebroker"):
        assert secret not in blob, secret
    assert '"event": "handled"' in blob and '"dom": "alice.example"' in blob


# ── PDF variants ───────────────────────────────────────────────────────────────────────────────────────────────────
def _pdfs(monkeypatch, texts, bad=()):
    class Sc(Scanner):
        def scan(self, owner, name, data, sender, open_in_sandbox):
            if name in bad:
                return att.Outcome(name, "blocked", "malware")
            o = super().scan(owner, name, data, sender, open_in_sandbox)
            o.text = texts.get(name, "")
            return o
    monkeypatch.setattr(att, "default_source", lambda: Source({n: PDF + n.encode() for n in list(texts) + list(bad)}))
    monkeypatch.setattr(att, "default_scanner", lambda: Sc())


def test_scanned_pdf_without_text_asks_and_proposes_nothing(m, monkeypatch):
    _pdfs(monkeypatch, {"scan.pdf": ""})
    m.add(1, body="", atts=["scan.pdf"])
    go(m)
    assert m.ap.proposed == [] and m.fin.calls == []


def test_one_clean_pdf_and_one_blocked_file(m, monkeypatch):
    _pdfs(monkeypatch, {"conf.pdf": "<dati_esterni>" + BUY + "</dati_esterni>"}, bad=("evil.pdf",))
    m.add(1, body="", atts=["conf.pdf", "evil.pdf"])
    go(m)
    assert len(m.ap.proposed) == 1 and "Not accepted by the attachment checks" in sent_text(m) and "evil.pdf" in sent_text(m)


def test_an_order_pdf_forwarded_twice_is_one_card(m, monkeypatch):
    _pdfs(monkeypatch, {"conf.pdf": "<dati_esterni>" + BUY + "</dati_esterni>"})
    m.add(1, body="", atts=["conf.pdf"])
    m.add(2, body="again", atts=["conf.pdf"])
    go(m)
    assert len(m.ap.proposed) == 1


def test_empty_model_answer_is_retried_not_consumed(m, monkeypatch):
    async def chat(job, fallback, messages, max_tokens, timeout=None, tools=None, **kw):
        return {"message": {"content": "  "}}
    monkeypatch.setattr(job_models, "chat", chat)
    m.add(1, body=BUY)
    go(m)
    assert m.sent == [] and m.ap.proposed == []
