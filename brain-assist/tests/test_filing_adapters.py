# SPDX-License-Identifier: MPL-2.0
"""The remaining sources of SPEC §999.3 (`eri_mailbox`, `chat_export`), the `import_backlog` lane and the chat/voice kill switch of §999.7.
Invented names only; the Files server, the mailbox, the gate and the model are doubles."""
import asyncio
import hashlib
import json
import pathlib

import pytest

from assist.filing import adapters as ADP, backlog as BL, chat as CH, cards as C, decide as D, digest as DG, executor as X, jobs as J, proposer as PR, session as SS, sources as SRC, store as S, watcher as W
from test_filing_cards import BILLS, INB, NOW, WORKS, ctx_of, gas, run, world  # noqa: F401  (the fixtures of the cards tests)
from test_filing_cards import answer as card_answer

PDF = b"%PDF-invented gas invoice"
SHA = hashlib.sha256(PDF).hexdigest()
DIR1, DIR2 = "e0000000-0000-0000-0000-000000000001", "e0000000-0000-0000-0000-000000000002"


# ── eri_mailbox ─────────────────────────────────────────────────────────────

class Outcome:
    def __init__(self, name="Gas invoice.pdf", sha=SHA, text="Gas supply invoice electricity"):
        self.name, self.sha256, self.text = name, sha, text


PROV = {"profile": "docs", "sender_domain": "energy.example.org", "sha256": SHA, "name": "Gas invoice.pdf", "mailbox": "box1", "message": "m42"}


@pytest.fixture
def sink(world, monkeypatch):
    ff, st = world

    async def ctx(person, with_samples=False):
        return ff, await PR.load_context(ff, "alice", st.log, now=NOW), st
    monkeypatch.setattr(J, "_context", ctx)
    return ADP.FilingArchiveSink(), ff, st


def test_the_mailbox_sink_puts_a_card_in_front_of_the_person_and_saves_nothing(sink):
    sk, ff, st = sink
    aid = run(sk.archive("alice", Outcome(), PROV))
    card = st.get("alice", aid)
    assert card["source"] == "eri_mailbox" and card["state"] == "open" and card["payload"]["folder"]["uid"] == BILLS
    assert card["source_ref"] == f"box1\0m42\0{SHA}", "ids only: no file name in the clear column"
    assert "Gas invoice" not in card["source_ref"] and not [c for c in ff.calls if c[0] == "put"]


def test_the_mailbox_sink_is_silent_while_the_filer_is_off_or_the_person_has_not_turned_it_on(sink, monkeypatch, world):
    sk, ff, st = sink
    monkeypatch.setenv("FILING_MODE", "off")
    assert run(sk.archive("alice", Outcome(), PROV)) is None, "off: the profile job behaves as it did with no archive"
    monkeypatch.setenv("FILING_MODE", "propose")
    run(S.put("alice", {"enabled": False}, "app"))
    assert run(sk.archive("alice", Outcome(), PROV)) is None
    assert st.counts("alice") == {}


def test_a_hostile_reference_never_becomes_a_card(sink):
    sk, ff, st = sink
    for bad in ({**PROV, "message": "m1\0evil"}, {**PROV, "sha256": "zz"}, {**PROV, "mailbox": "../x y"}):
        assert run(sk.archive("alice", Outcome(sha=bad["sha256"]), bad)) is None
    assert st.counts("alice") == {}


def test_a_yes_fetches_the_attachment_again_through_the_gate_and_saves_it_create_only(sink, monkeypatch):
    sk, ff, st = sink
    seen = []

    async def fetch(person, ref):
        seen.append(ref)
        return "Gas invoice.pdf", PDF
    monkeypatch.setitem(SRC.FETCHERS, "eri_mailbox", fetch)
    card = st.get("alice", run(sk.archive("alice", Outcome(), PROV)))
    r = card_answer(ff, st, card, "approve")
    assert r.ok and seen == [f"box1\0m42\0{SHA}"]
    assert [c for c in ff.calls if c[0] == "put"] == [("put", "houses", BILLS, "Gas invoice.pdf")]
    assert st.log.get(r.log_id)["source"] == "eri_mailbox"


def test_the_fetch_checks_the_sha_and_the_mailbox_and_the_scan(monkeypatch):
    from assist import himalaya, mail_profile_attach as att, mail_profiles as mp

    class Acc:
        name = "box1"
    monkeypatch.setattr(himalaya, "account", lambda n: Acc() if n == "box1" else None)
    monkeypatch.setattr(mp, "sendable_accounts", lambda: ("box1",))

    async def read(acc, mid):
        return himalaya.Message({}, "", ["Gas invoice.pdf"])
    monkeypatch.setattr(himalaya, "read_message", read)

    class Src:
        async def fetch(self, acc, mid, name):
            return PDF

    class Scan:
        av_only_supported = False

        def __init__(self, scanned=True, sha=SHA):
            self.scanned, self.sha = scanned, sha

        def scan(self, owner, name, data, sender, open_in_sandbox):
            return att.Outcome(name, "delivered", sha256=self.sha, scanned=self.scanned)
    ok = run(ADP.fetch_eri_mailbox("alice", f"box1\0m42\0{SHA}", source=Src(), scanner=Scan()))
    assert ok == ("Gas invoice.pdf", PDF)
    for why, kw, ref in (("a different file now", dict(sha="1" * 64), f"box1\0m42\0{SHA}"), ("no scan ran", dict(scanned=False), f"box1\0m42\0{SHA}"),
                         ("not an assistant mailbox", {}, f"box9\0m42\0{SHA}"), ("bad ref", {}, "box1\0m42")):
        with pytest.raises(SRC.FetchError):
            run(ADP.fetch_eri_mailbox("alice", ref, source=Src(), scanner=Scan(**kw)))


# ── chat_export ─────────────────────────────────────────────────────────────

def test_a_chat_file_is_staged_in_the_inbox_and_then_proposed_as_chat_export(world):
    ff, st = world
    r = run(ADP.stage_chat_file("alice", "Gas bill chat.pdf", b"chat-pdf", mime="application/pdf", port=ff, store=st))
    assert r["ok"] and r["space"] == "houses" and ff.items["houses"][r["uid"]]["parent"] == INB
    ff.doc(r["uid"], doc_type="invoice", correspondent="Energy Example", text="Gas supply invoice electricity")
    ff.items["houses"][r["uid"]]["mtime"] = NOW - 3600
    again = run(ADP.stage_chat_file("alice", "Gas bill chat.pdf", b"chat-pdf-2", port=ff, store=st))
    assert again["name"] == "Gas bill chat (2).pdf", "create-only: a taken name is numbered, never overwritten"
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards >= 1
    cards = st.list("alice", ("open", "later"))
    assert {c["source"] for c in cards} == {"chat_export"}
    assert ADP.is_chat_export(st, "alice", r["uid"]) and not ADP.is_chat_export(st, "alice", "somebody-elses")


def test_a_chat_file_that_is_not_a_document_or_while_off_is_not_staged(world, monkeypatch):
    ff, st = world
    assert run(ADP.stage_chat_file("alice", ".DS_Store", b"x", port=ff, store=st))["code"] == "system"
    assert run(ADP.stage_chat_file("alice", "clip.mp4", b"x", port=ff, store=st))["code"] == "media"
    monkeypatch.setenv("FILING_MODE", "off")
    assert run(ADP.stage_chat_file("alice", "Gas bill.pdf", b"x", port=ff, store=st))["code"] == "off"
    assert not [c for c in ff.calls if c[0] == "put"]


# ── import_backlog ──────────────────────────────────────────────────────────

def folder(ff, uid, name):
    ff.mkdir("houses", uid, name, INB)
    ff.items["houses"][uid]["mtime"] = NOW - 3600


def test_a_dropped_folder_is_one_backlog_decision_never_a_card_and_never_in_the_digest(world):
    ff, st = world
    folder(ff, DIR1, "Electricity gas water 2019")
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 0 and res.backlog == 1 and st.counts("alice") == {}
    bl = BL.Backlog(log=st.log)
    assert bl.counts("alice") == {"open": 1}
    assert DG.counts(st, "alice", NOW) == {"filed": 0, "confirm": 0}
    blob = b"".join(p.read_bytes() for p in pathlib.Path(st.dir).glob("filing_backlog.sqlite*"))
    assert b"Electricity" not in blob, "the folder's name is sealed"
    assert run(W.scan(ff, ctx_of(ff, st), st, now=NOW)).backlog == 0, "marked once"


def test_an_import_burst_is_marked_for_good_even_when_the_pile_shrinks(world, monkeypatch):
    ff, st = world
    monkeypatch.setattr(W, "BURST", 5)
    uids = []
    for i in range(8):
        u = ff.add("houses", INB, f"Old scan {i}.pdf", b"s%d" % i)
        ff.items["houses"][u]["mtime"] = NOW - 3600
        uids.append(u)
    assert run(W.scan(ff, ctx_of(ff, st), st, now=NOW)).backlog == 8
    for u in uids[:5]:
        del ff.items["houses"][u]
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 0 and res.backlog == 0 and st.counts("alice") == {}, "three left, below the burst: still the import's, never cards"
    assert BL.Backlog(log=st.log).counts("alice") == {"open": 8}, "all eight stay marked, whatever is left"


def backlog_step(ff, st, sess):
    ctx = ctx_of(ff, st)
    return SS.next_step(st, ctx, "alice", sess, NOW), ctx


def test_the_weekly_session_takes_at_most_one_backlog_folder_and_a_yes_moves_it_undoably(world):
    ff, st = world
    folder(ff, DIR1, "Electricity gas water 2019")
    folder(ff, DIR2, "Electricity gas water 2020")
    run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    sess = SS.start(st, "alice", 5, NOW)
    s, ctx = backlog_step(ff, st, sess)
    assert s["kind"] == "backlog" and s["folder"] == ["Bills"] and s["items"][0]["name"].startswith("Electricity gas water") and len(s["items"][0]["fp"]) == 16
    ex = X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get)
    bad = run(SS.answer(st, ctx, ex, "alice", sess, s["id"], "yes", {s["items"][0]["id"]: "0" * 16}, now=NOW))
    assert (bad.done, bad.refused) == (0, 1) and ff.items["houses"][s["items"][0]["id"]]["parent"] == INB, "a stale fingerprint moves nothing"
    out = run(SS.answer(st, ctx, ex, "alice", sess, s["id"], "yes", {s["items"][0]["id"]: s["items"][0]["fp"]}, now=NOW))
    assert out.done == 1 and ff.items["houses"][s["items"][0]["id"]]["parent"] == BILLS
    sess = SS._sess_row(st, "alice", sess["id"])
    nxt, _ = backlog_step(ff, st, sess)
    assert nxt.get("closed"), "ONE folder-level group per session"
    other = BL.Backlog(log=st.log).open_dirs("alice")
    assert [d["item_uid"] for d in other] == [DIR2 if s["items"][0]["id"] == DIR1 else DIR1]


def test_a_no_closes_a_backlog_folder_for_good_and_skipping_does_not(world):
    ff, st = world
    folder(ff, DIR1, "Electricity gas water 2019")
    run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    sess = SS.start(st, "alice", 5, NOW)
    s, ctx = backlog_step(ff, st, sess)
    ex = X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get)
    run(SS.answer(st, ctx, ex, "alice", sess, s["id"], "skip", None, now=NOW))
    assert BL.Backlog(log=st.log).counts("alice") == {"open": 1}
    s2, _ = backlog_step(ff, st, SS.start(st, "alice", 5, NOW + 400))
    assert s2["kind"] == "backlog"
    sess2 = SS.start(st, "alice", 5, NOW + 400)
    run(SS.answer(st, ctx, ex, "alice", sess2, s2["id"], "no", None, now=NOW + 400))
    assert BL.Backlog(log=st.log).counts("alice") == {"declined": 1}
    s3, _ = backlog_step(ff, st, SS.start(st, "alice", 5, NOW + 900))
    assert s3.get("closed")


def test_a_backlog_folder_nothing_points_to_is_not_offered(world):
    ff, st = world
    folder(ff, DIR1, "Zzz qqq")
    run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    s, _ = backlog_step(ff, st, SS.start(st, "alice", 5, NOW))
    assert s.get("closed")


# ── the chat and voice kill switch ──────────────────────────────────────────

class P_:
    def __init__(self, uid="alice"):
        self.user_id = uid


class Sess:
    id = "s1"


def say(text, uid="alice", sid="s1", **kw):
    s = Sess()
    s.id = sid
    return run(CH.handle(P_(uid), s, text, **kw))


def test_the_stop_phrase_asks_one_line_then_a_yes_turns_the_filer_off_and_undoes_nothing(world):
    ff, st = world
    CH.PENDING.clear()
    r = say("Smetti di archiviare", lang="it")
    assert r.text == "Vuoi che smetta di archiviare? Quello che ho già messo a posto resta dov'è." and r.confirm["tool"] == "filing_stop" and "\n" not in r.text
    assert S.settings_of("alice")["enabled"] is True, "asking changes nothing"
    done = say("sì", lang="it")
    assert done.text.startswith("Ho smesso di archiviare") and S.settings_of("alice")["enabled"] is False
    assert say("sì") is None, "no question pending any more: an ordinary message"


def test_anything_but_a_yes_forgets_the_question(world):
    ff, st = world
    CH.PENDING.clear()
    say("stop filing")
    assert say("no").text == "All right, I keep filing."
    assert S.settings_of("alice")["enabled"] is True
    say("stop filing")
    assert say("what is the weather?") is None and S.settings_of("alice")["enabled"] is True
    assert say("yes") is None, "the question was forgotten with the unrelated message"


def test_the_phrase_is_an_ordinary_message_unless_the_filer_is_on_for_that_person(world, monkeypatch):
    ff, st = world
    CH.PENDING.clear()
    assert say("stop filing", uid="bob") is None, "bob never turned it on"
    assert say("stop filing", uid="family") is None
    assert say("stop filing", channel={"role": "guest"}) is None
    monkeypatch.setenv("FILING_MODE", "off")
    assert say("stop filing") is None
    assert not CH.PENDING


def test_a_pending_question_is_per_session_and_expires(world):
    ff, st = world
    CH.PENDING.clear()
    say("stop filing", sid="a", now=NOW)
    assert say("yes", sid="b") is None and S.settings_of("alice")["enabled"] is True
    say("stop filing", sid="a", now=NOW)
    assert say("yes", sid="a", now=NOW + CH.ASK_TTL_S + 1) is None and S.settings_of("alice")["enabled"] is True


def test_the_turn_hook_costs_nothing_while_the_filer_is_off(monkeypatch):
    from assist.orchestration import turn
    monkeypatch.delenv("FILING_MODE", raising=False)
    assert run(turn._filing_stop(P_(), Sess(), "smetti di archiviare", None)) is None


def test_the_chat_tool_needs_an_explicit_order_and_an_attachment(world, monkeypatch):
    from assist import attachments
    from assist.tool_core import ToolContext
    ff, st = world

    class Principal_:
        user_id, token_name = "alice", "app-alice-phone"
    a = attachments.Attachment(id="a1", name="Gas bill chat.pdf", mime="application/pdf", data=b"chat-pdf", kind="pdf")

    class Sess_:
        attachments = [a]
        attachments_at = __import__("time").time()
    ctx = ToolContext(principal=Principal_(), session=Sess_(), user_text="what is in this file?")
    assert "must ask to keep or file" in run(ADP._keep(ctx, {}))
    staged = []

    async def stage(person, name, data, **kw):
        staged.append(name)
        return {"ok": True, "code": "staged"}
    monkeypatch.setattr(ADP, "stage_chat_file", stage)
    ctx = ToolContext(principal=Principal_(), session=Sess_(), user_text="please save this file")
    assert "saved in the person's To sort folder" in run(ADP._keep(ctx, {})) and staged == ["Gas bill chat.pdf"]
