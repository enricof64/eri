# SPDX-License-Identifier: MPL-2.0
"""Decision cards of the filing assistant (SPEC §999.5): propose -> card -> the person's tap -> a logged, undoable move; the model's limits;
photos stay out; shared-space warnings; corrections and rule candidates; the shadow record of the gate. Invented names only."""
import asyncio
import json
import pathlib

import pytest

from assist.filing import cards as C, decide as D, executor as X, log as L, model as M, policy as P, proposer as PR, routes as R, sources as SRC, store as S, watcher as W
from conftest import bearer
from test_filing_executor import FakeFiles as BaseFiles

A, B, AG = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_agent")
INB, BILLS, WORKS, ELM, HEALTH, FAM_DOCS, FAM_INBOX = ("1b000000-0000-0000-0000-00000000000%d" % i for i in range(1, 8))
NOW = 1_800_000_000.0


def policy(space="houses", **over):
    base = {"schema": 1, "space_label": space.title(), "locale": "en", "roles": {"inbox": {"name": "To sort", "uid": INB if space == "houses" else FAM_INBOX}, "archive": {"name": "Archive"}},
            "filers": ["alice"],
            "rules": [{"id": "r1", "when": {"sender_domain": ["energy.example.org"]}, "then": {"folder": BILLS}, "origin": "person"},
                      {"id": "r2", "when": {"correspondent": ["energy example"]}, "then": {"folder": BILLS}, "origin": "person"}] if space == "houses" else [],
            "taxonomy": [{"name": "Bills", "uid": BILLS, "role": "bucket", "about": "electricity gas water internet utility"},
                         {"name": "Works", "uid": WORKS, "role": "bucket", "about": "builder quote renovation"}] if space == "houses" else
                        [{"name": "Docs", "uid": FAM_DOCS, "role": "bucket", "about": "lawyer court dispute family documents"}]}
    if space == "family":
        base["rules"] = [{"id": "r9", "when": {"doc_type": ["lawyer_letter"]}, "then": {"folder": FAM_DOCS}, "origin": "person"}]
    base.update(over)
    return P.validate(base)


class Files(BaseFiles):
    """The executor's in-memory Files plus the calls the proposer and the watcher make: spaces, the policy file, item docs."""

    def __init__(self, pols=None):
        super().__init__()
        self.pols = pols if pols is not None else {"houses": policy("houses"), "family": policy("family")}
        for u in ("d-bills", "d-taxes", "d-inbox"):          # the base fake's folders carry non-hex ids: the policy binds hex uids
            del self.items["houses"][u]
        for u, n in ((INB, "To sort"), (BILLS, "Bills"), (WORKS, "Works")):
            self.mkdir("houses", u, n, "root-h")
        self.mkdir("family", FAM_INBOX, "To sort", "root-f")
        self.mkdir("family", FAM_DOCS, "Docs", "root-f")
        self.spaces_ = [{"name": "houses", "scope": "alice", "writable": True, "role": "owner", "manage": True, "root": "root-h"},
                        {"name": "family", "scope": "family", "writable": True, "role": "write", "manage": False, "root": "root-f"}]

    async def spaces(self):
        return self.spaces_

    async def get(self, space, folder, name):
        if name != P.FILE_NAME or space not in self.pols or self.pols[space] is None:
            return None
        return P.dump(self.pols[space]), "rev-1"

    def doc(self, uid, space="houses", **kw):
        self.items[space][uid]["doc"] = kw
        self.items[space][uid]["mtime"] = NOW - 3600


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(L.FilingLog, "_key", lambda self: b"k" * 32)
    monkeypatch.setenv("FILING_MODE", "propose")
    monkeypatch.setenv("FILING_SETTINGS_STORE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("FILING_LOG_DIR", str(tmp_path / "log"))
    asyncio.run(S.put("alice", {"enabled": True, "spaces": {"houses": {"allow": True}, "family": {"allow": True}}}, "app"))
    async def no_model(system, user):                     # the model is a seam: never reached from a test unless the test passes its own
        return None
    monkeypatch.setattr(M, "default_ask", no_model)
    ff = Files()
    st = C.CardStore(str(tmp_path / "log"))
    return ff, st


def run(c):
    return asyncio.run(c)


def ctx_of(ff, st):
    return run(PR.load_context(ff, "alice", st.log, now=NOW))


def gas(ff, name="Gas bill December.pdf", **doc):
    u = ff.add("houses", INB, name, name.encode())
    ff.doc(u, doc_type="invoice", correspondent="Energy Example", text="Gas supply invoice electricity", **doc)
    return D.Item(source="inbox", name=name, space_from="houses", sender="billing@energy.example.org", doc_type="invoice", correspondent="Energy Example",
                  text="Gas supply invoice electricity", uid=u, content_hash=ff.items["houses"][u]["hash"])


# ── from an item to a card ──────────────────────────────────────────────────

def test_propose_makes_one_card_and_moves_nothing(world):
    ff, st = world
    ctx = ctx_of(ff, st)
    assert {s.name for s in ctx.spaces} == {"houses", "family"} and ctx.inbox["houses"] == INB
    item = gas(ff)
    dec, card = run(PR.propose(item, ctx, st, now=NOW))
    assert dec.kind == "ask" and card and card["state"] == "open" and card["payload"]["folder"]["uid"] == BILLS
    assert ff.items["houses"][item.uid]["parent"] == INB, "a card is a question: nothing moved"
    v = C.view(card)
    assert v["folder"]["path"] == ["Bills"] and v["default"] == "folder" and v["nonce"] and "text" not in json.dumps(v)
    assert "Gas supply" not in json.dumps(v)
    # the same item again is the same card
    assert run(PR.propose(item, ctx, st, now=NOW))[1] is None


def test_names_and_paths_are_sealed_in_the_card_store(world):
    ff, st = world
    item = gas(ff, "Secret plumbing invoice.pdf")
    run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    blob = b"".join(p.read_bytes() for p in pathlib.Path(st.dir).glob("filing_cards.sqlite*"))
    assert b"Secret plumbing" not in blob and b"Bills" not in blob and b"Gas supply" not in blob


def test_beyond_the_daily_limit_a_card_waits_for_the_weekly_session(world):
    ff, st = world
    ctx = ctx_of(ff, st)
    ctx.settings["digest"]["max_cards_per_day"] = 2
    states = []
    for i in range(4):
        _d, c = run(PR.propose(gas(ff, f"Gas bill {i}.pdf"), ctx, st, now=NOW))
        states.append(c["state"])
    assert states == ["open", "open", "later", "later"]
    assert len(st.list("alice", ("open",))) == 2 and len(st.list("alice", ("later",))) == 2


def test_pictures_stay_out_unless_they_are_documents(world):
    ff, st = world
    ctx = ctx_of(ff, st)
    for name, doc_type, why in (("IMG_2041.jpg", "", "photo"), ("holiday.heic", "photo", "photo"), ("clip.mp4", "", "media"), (".DS_Store", "", "system"),
                                (".eri-filing.json", "", "system"), ("~$draft.docx", "", "system")):
        item = D.Item(source="inbox", name=name, space_from="houses", doc_type=doc_type, uid=name)
        dec, card = run(PR.propose(item, ctx, st, now=NOW))
        assert card is None and dec.kind == "stay" and dec.reason == why, (name, dec.reason)
    receipt = D.Item(source="inbox", name="IMG_2042.jpg", space_from="houses", sender="billing@energy.example.org", doc_type="receipt", text="gas electricity bill", mime="image/jpeg", uid="r1")
    assert SRC.skip_reason(receipt.name, mime=receipt.mime, doc_type="receipt") is None, "a receipt photographed is a document"
    assert run(PR.propose(receipt, ctx, st, now=NOW))[1] is not None


def test_a_space_whose_filers_do_not_list_the_person_is_never_a_candidate(world):
    ff, st = world
    ff.pols["houses"] = policy("houses", filers=["bob"])
    ctx = ctx_of(ff, st)
    dec, card = run(PR.propose(gas(ff), ctx, st, now=NOW))
    assert card is None and dec.kind == "stay"


def test_a_missing_or_broken_policy_means_the_space_is_not_filed_into(world):
    ff, st = world
    ff.pols["family"] = None
    ctx = ctx_of(ff, st)
    assert [s.name for s in ctx.spaces] == ["houses"] and "family:no_policy" in ctx.skipped
    broken = policy("family")
    broken["sensitive_ok"] = ["legal"]          # edited by hand: the schema refuses it and the whole space is left alone
    ff.get = _raw_get(ff, {"houses": P.dump(policy("houses")), "family": json.dumps({**broken}).encode()})
    ctx = ctx_of(ff, st)
    assert [s.name for s in ctx.spaces] == ["houses"] and "family:invalid_policy" in ctx.skipped


def _raw_get(ff, raw):
    async def get(space, folder, name):
        return (raw[space], "rev-1") if name == P.FILE_NAME and space in raw else None
    return get


def test_a_legal_document_into_a_shared_space_always_warns_and_defaults_to_keeping_it(world):
    ff, st = world
    ctx = ctx_of(ff, st)
    assert [s.shared_with for s in ctx.spaces if s.name == "family"] == [("alice", "family")[1:]], "another scope's space counts as shared"
    u = ff.add("houses", INB, "Letter from the lawyer.pdf", b"l")
    item = D.Item(source="inbox", name="Letter from the lawyer.pdf", space_from="houses", doc_type="lawyer_letter", text="lawyer court dispute family documents", uid=u)
    dec, card = run(PR.propose(item, ctx, st, now=NOW))
    assert card and "sensitive_shared" in dec.must_ask and dec.kind != "file", "legal into a shared space is a card, whatever the mode"
    v = C.view(card)
    assert v["warning"] and v["default"] == "keep" and v["anyway"][0]["space"] == "family"
    # even if the policy lists `legal` among the classes that are fine there, the code does not excuse it
    sp = next(s for s in ctx.spaces if s.name == "family")
    sp.policy = {**sp.policy, "sensitive_ok": ["legal", "finance"]}
    assert D.shared_warn(sp, ["legal"]) and not D.shared_warn(sp, ["finance"])


# ── the person's tap ────────────────────────────────────────────────────────

def answer(ff, st, card, action, **kw):
    ctx = ctx_of(ff, st)
    ex = X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get)
    return run(PR.answer(card, action, ctx, ex, st, now=NOW, **kw))


def test_approve_moves_by_uid_logs_it_and_teaches_a_habit(world):
    ff, st = world
    item = gas(ff)
    _d, card = run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    r = answer(ff, st, card, "approve")
    assert r.ok and r.code == "done"
    assert ff.items["houses"][item.uid]["parent"] == BILLS
    row = st.log.get(r.log_id)
    assert row["state"] == "done" and row["decided_by"] == "person" and row["kind"] == "move"
    assert st.get("alice", card["id"])["state"] == "approved"
    assert [h for h in st.log.habits("alice") if h["folder_uid"] == BILLS][0]["count"] == 1
    assert not answer(ff, st, st.get("alice", card["id"]), "approve").ok, "a second tap does not move twice"


def test_later_and_keep_change_nothing_and_do_not_open_a_files_session(world):
    ff, st = world
    item = gas(ff)
    _d, card = run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    assert answer(ff, st, card, "later").code == "later" and st.get("alice", card["id"])["state"] == "later"
    assert ff.items["houses"][item.uid]["parent"] == INB
    assert answer(ff, st, st.get("alice", card["id"]), "keep").code == "kept"
    assert ff.items["houses"][item.uid]["parent"] == INB and not [c for c in ff.calls if c[0] == "ops"]


def test_another_place_must_be_a_folder_of_an_allowed_space_and_it_is_a_correction(world):
    ff, st = world
    first = gas(ff, "Gas bill 1.pdf")
    ctx = ctx_of(ff, st)
    _d, card = run(PR.propose(first, ctx, st, now=NOW))
    assert not answer(ff, st, card, "other", space="houses", folder="f0000000-0000-0000-0000-000000000000").ok, "a folder that is not in the policy"
    assert not answer(ff, st, card, "other", space="elsewhere", folder=BILLS).ok
    r = answer(ff, st, card, "other", space="houses", folder=WORKS)
    assert r.ok and ff.items["houses"][first.uid]["parent"] == WORKS
    hab = {h["folder_uid"]: h for h in st.log.habits("alice")}
    assert hab[WORKS]["count"] == 1
    # nothing is a candidate yet: one correction is not a rule
    assert st.rule_candidates("alice") == []
    second = gas(ff, "Gas bill 2.pdf")
    _d, card2 = run(PR.propose(second, ctx_of(ff, st), st, now=NOW))
    answer(ff, st, card2, "other", space="houses", folder=WORKS)
    cands = st.rule_candidates("alice")
    assert len(cands) == 1 and cands[0]["folder"] == WORKS and cands[0]["domain"] == "energy.example.org" and cands[0]["doc_type"] == "invoice"


def test_saying_always_makes_a_rule_candidate_at_once(world):
    ff, st = world
    _d, card = run(PR.propose(gas(ff), ctx_of(ff, st), st, now=NOW))
    assert answer(ff, st, card, "approve", always=True).ok
    assert len(st.rule_candidates("alice")) == 1


def test_a_mail_attachment_is_fetched_through_the_gate_and_saved_create_only(world, monkeypatch):
    ff, st = world
    seen = []

    async def fetch(person, ref):
        seen.append(ref)
        return "Gas bill.pdf", b"PDF-gas"
    monkeypatch.setitem(SRC.FETCHERS, "mail_attachment", fetch)
    item = SRC.item_from_mail("Gas bill.pdf", "billing@energy.example.org", text="Gas supply invoice electricity", doc_type="invoice", ref="box1\0m42\0a1")
    _d, card = run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    assert card and card["source"] == "mail_attachment" and card["source_ref"] == "box1\0m42\0a1"
    r = answer(ff, st, card, "approve")
    assert r.ok and seen == ["box1\0m42\0a1"]
    assert [c for c in ff.calls if c[0] == "put"] == [("put", "houses", BILLS, "Gas bill.pdf")]
    row = st.log.get(r.log_id)
    assert row["kind"] == "save" and row["source"] == "mail_attachment"
    monkeypatch.setitem(SRC.FETCHERS, "mail_attachment", None)
    assert SRC.FETCHERS["mail_attachment"] is None


def test_a_blocked_attachment_is_never_saved(world, monkeypatch):
    ff, st = world

    async def fetch(person, ref):
        raise SRC.FetchError("blocked")
    monkeypatch.setitem(SRC.FETCHERS, "mail_attachment", fetch)
    item = SRC.item_from_mail("Gas bill.pdf", "billing@energy.example.org", text="Gas supply invoice electricity", doc_type="invoice", ref="box1\0m42\0a1")
    _d, card = run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    r = answer(ff, st, card, "approve")
    assert not r.ok and r.code == "fetch_blocked" and not [c for c in ff.calls if c[0] == "put"]


# ── the shadow record of the evaluation gate ────────────────────────────────

def test_shadow_counts_only_answered_cards_the_deterministic_layers_would_have_filed(world):
    ff, st = world
    ff.pols["houses"] = policy("houses", rules=[{"id": "r1", "when": {"sender_domain": ["energy.example.org"]}, "then": {"folder": BILLS}, "origin": "person"}])
    ctx = ctx_of(ff, st)
    cards = [run(PR.propose(gas(ff, f"Gas bill {i}.pdf"), ctx, st, now=NOW))[1] for i in range(3)]
    assert all(c["auto_folder"] == BILLS for c in cards), "the rule alone would have filed these"
    assert {k: v for k, v in st.shadow("alice", "houses").items() if k != "first"} == {"decisions": 0, "agreed": 0}, "nothing answered yet"
    answer(ff, st, cards[0], "approve")
    answer(ff, st, cards[1], "other", space="houses", folder=WORKS)
    answer(ff, st, cards[2], "later")
    sh = st.shadow("alice", "houses")
    assert (sh["decisions"], sh["agreed"]) == (2, 1)
    # an item only the model liked is not a shadow decision
    async def sure(s, u):
        return json.dumps({"n": 1, "confidence": "high", "sensitive": []})
    plain = D.Item(source="inbox", name="Quote.pdf", space_from="houses", text="builder quote renovation", uid="q1")
    _d, c = run(PR.propose(plain, ctx, st, ask=sure, now=NOW))
    assert c["auto_folder"] is None


# ── the watcher ─────────────────────────────────────────────────────────────

def test_the_watcher_files_only_settled_documents_from_the_inbox(world):
    ff, st = world
    good = gas(ff, "Gas bill January.pdf")
    fresh = ff.add("houses", INB, "Gas bill February.pdf", b"f")
    ff.items["houses"][fresh]["mtime"] = NOW - 5                       # still being written
    ff.add("houses", INB, ".DS_Store", b"x")
    ff.mkdir("houses", "1b000000-0000-0000-0000-0000000000aa", "Scans March", INB)
    ph = ff.add("houses", INB, "IMG_1.jpg", b"p")
    ff.items["houses"][ph]["mtime"] = NOW - 3600
    ff.items["houses"][ph]["mime"] = "image/jpeg"
    for u in (good.uid,):
        ff.items["houses"][u]["mtime"] = NOW - 3600
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 1 and res.skipped.get("unsettled") == 1 and res.skipped.get("system") == 1 and res.skipped.get("folder") == 1 and res.skipped.get("photo") == 1
    assert [c["payload"]["name"] for c in st.list("alice", ("open",))] == ["Gas bill January.pdf"]


def test_the_watcher_also_reads_the_downloads_folder_of_the_inbox_one_device_level_down(world):
    ff, st = world
    dl = "1b000000-0000-0000-0000-0000000000d1"
    mac = "1b000000-0000-0000-0000-0000000000d2"
    ff.mkdir("houses", dl, "Downloads", INB)
    ff.mkdir("houses", mac, "Mac", dl)
    for parent, name in ((dl, "Gas bill May.pdf"), (mac, "Gas bill June.pdf")):
        u = ff.add("houses", parent, name, name.encode())
        ff.doc(u, doc_type="invoice", correspondent="Energy Example", text="Gas supply invoice electricity")
        ff.items["houses"][u]["mtime"] = NOW - 3600
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 2 and res.skipped.get("folder") is None and res.backlog == 0
    assert sorted(c["payload"]["name"] for c in st.list("alice", ("open",))) == ["Gas bill June.pdf", "Gas bill May.pdf"]


def test_a_file_that_sits_in_a_nobrain_place_carries_the_flag_into_the_decision(world):
    ff, st = world
    out = gas(ff, "Gas bill March.pdf")
    inside = gas(ff, "Gas bill April.pdf")
    ff.items["houses"][inside.uid]["nobrain"] = True           # what ERI Files says about a file under a `.nobrain` folder
    for it in (out, inside):
        ff.items["houses"][it.uid]["mtime"] = NOW - 3600
    # the item as Files describes it, through the same helper every caller uses
    full = run(ff.item("houses", inside.uid))
    assert SRC.item_from_files(full, "houses", full.get("doc") or {}).nobrain_from is True
    assert SRC.item_from_files({"name": "x"}, "houses").nobrain_from is False, "an older server says nothing: not marked"
    assert SRC.item_from_files({"nobrain": True}, "houses", nobrain=False).nobrain_from is False, "an explicit answer wins"
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 2
    by = {c["payload"]["name"]: c for c in st.list("alice", ("open",))}
    assert "nobrain_exit" in by["Gas bill April.pdf"]["must_ask"], "leaving a `.nobrain` place is always the person's decision"
    assert "nobrain_exit" not in by["Gas bill March.pdf"]["must_ask"]


def test_more_than_the_burst_is_an_import_not_a_flow_of_documents(world, monkeypatch):
    ff, st = world
    monkeypatch.setattr(W, "BURST", 5)
    for i in range(8):
        u = ff.add("houses", INB, f"Old scan {i}.pdf", b"s%d" % i)
        ff.items["houses"][u]["mtime"] = NOW - 3600
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.backlog == 8 and res.cards == 0 and st.counts("alice") == {}


# ── the routes ──────────────────────────────────────────────────────────────

@pytest.fixture
def web(client, fake, world, tmp_path, monkeypatch):
    from assist.mcp_client import broker
    ff, st = world
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}, {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice-phone")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob-phone")
    fake.add_token("sbmcp_agent", "alice", ["alice"], name="pi-agent")
    monkeypatch.setenv("MCP_BROKER_KEY_FILE", str(tmp_path / "k.pem"))
    monkeypatch.setenv("FILING_FILES_URL", "http://files.example:8795")
    monkeypatch.setattr(R, "port_factory", lambda person, token: ff)
    broker.reset()
    yield ff, st
    broker.reset()


def test_the_routes_need_the_cards_own_nonce_and_the_persons_own_client(client, web):
    ff, st = web
    item = gas(ff)
    _d, card = run(PR.propose(item, ctx_of(ff, st), st, now=NOW))
    lst = client.get("/v1/filing/cards", headers=A).json()
    assert [c["id"] for c in lst["cards"]] == [card["id"]] and lst["cards"][0]["folder"]["path"] == ["Bills"]
    assert client.get("/v1/filing/cards", headers=B).json()["cards"] == [], "nobody else's cards"
    assert client.get("/v1/filing/cards", headers=AG).status_code == 403
    url = f"/v1/filing/cards/{card['id']}/approve"
    assert client.post(url, json={"nonce": "wrong"}, headers=A).status_code == 403
    assert client.post(url, json={"nonce": "n\u00f6nce-\u2713"}, headers=A).status_code == 403    # non-ASCII is a refusal, not a 500
    assert client.post(url, json={"nonce": card["nonce"]}, headers=B).status_code == 404
    assert client.post(url, json={"nonce": card["nonce"]}, headers=AG).status_code == 403
    assert client.post(f"/v1/filing/cards/{card['id']}/delete", json={"nonce": card["nonce"]}, headers=A).status_code == 422
    assert ff.items["houses"][item.uid]["parent"] == INB
    r = client.post(url, json={"nonce": card["nonce"]}, headers=A)
    assert r.status_code == 200 and r.json()["result"] == "done" and ff.items["houses"][item.uid]["parent"] == BILLS
    assert client.post(url, json={"nonce": card["nonce"]}, headers=A).status_code == 409
    assert client.get("/v1/filing/cards", headers=A).json()["cards"] == []


def test_the_cards_are_off_while_filing_is_off(client, web, monkeypatch):
    monkeypatch.setenv("FILING_MODE", "off")
    assert client.get("/v1/filing/cards", headers=A).json()["error"]["code"] == "filing.off"


# ── after review: the warning cannot be bypassed, pictures reach the pipeline's verdict, the filer files by itself only when everything allows ──

def legal_card(ff, st):
    ctx = ctx_of(ff, st)
    u = ff.add("houses", INB, "Letter from the lawyer.pdf", b"l")
    item = D.Item(source="inbox", name="Letter from the lawyer.pdf", space_from="houses", doc_type="lawyer_letter", text="lawyer court dispute family documents", uid=u)
    _d, card = run(PR.propose(item, ctx, st, now=NOW))
    return u, card


def test_another_place_into_a_shared_space_needs_an_explicit_anyway_for_a_legal_document(world):
    ff, st = world
    u, card = legal_card(ff, st)
    assert card and "sensitive_shared" in card["must_ask"]
    r = answer(ff, st, card, "other", space="family", folder=FAM_DOCS)
    assert not r.ok and r.code == "sensitive_shared" and "sees everything" in r.detail and ff.items["houses"][u]["parent"] == INB
    r = answer(ff, st, card, "approve")                                       # the card's own proposed folder is the shared one: same rule
    assert not r.ok and r.code == "sensitive_shared" and ff.items["houses"][u]["parent"] == INB
    r = answer(ff, st, card, "approve", anyway=True)
    assert r.ok, r
    # a harmless document into the same space needs no «anyway»
    g = gas(ff, "Gas bill X.pdf")
    _d, c2 = run(PR.propose(g, ctx_of(ff, st), st, now=NOW))
    assert answer(ff, st, c2, "other", space="family", folder=FAM_DOCS).ok


def test_the_route_refuses_a_legal_document_into_a_shared_space_without_anyway(client, web):
    ff, st = web
    u, card = legal_card(ff, st)
    url = f"/v1/filing/cards/{card['id']}/other"
    r = client.post(url, json={"nonce": card["nonce"], "space": "family", "folder": FAM_DOCS}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "filing.sensitive_shared"
    assert ff.items["houses"][u]["parent"] == INB
    assert client.post(url, json={"nonce": card["nonce"], "space": "family", "folder": FAM_DOCS, "anyway": "yes"}, headers=A).status_code == 409, "only a real true"


def test_a_picture_is_judged_by_the_pipelines_doc_type_not_by_its_extension(world):
    ff, st = world
    for name, dt in (("IMG_9.jpg", "receipt"), ("IMG_10.jpg", "photo")):
        u = ff.add("houses", INB, name, name.encode())
        ff.items["houses"][u].update(mtime=NOW - 3600, mime="image/jpeg", doc={"doc_type": dt, "correspondent": "Energy Example", "text": "gas electricity"})
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.cards == 1 and res.skipped == {"photo": 1}
    assert [c["payload"]["name"] for c in st.list("alice", ("open",))] == ["IMG_9.jpg"], "the receipt is a document, the photo stays in the photo service"
    assert SRC.skip_reason("IMG_9.jpg", mime="image/jpeg", doc_known=False) is None and SRC.skip_reason("IMG_9.jpg", mime="image/jpeg") == "photo"


def test_the_daily_cap_counts_cards_opened_today_not_cards_still_open(world):
    ff, st = world
    ctx = ctx_of(ff, st)
    ctx.settings["digest"]["max_cards_per_day"] = 1
    _d, first = run(PR.propose(gas(ff, "Gas bill 1.pdf"), ctx, st, now=NOW))
    assert first["state"] == "open"
    answer(ff, st, first, "approve")
    _d, second = run(PR.propose(gas(ff, "Gas bill 2.pdf"), ctx, st, now=NOW))
    assert second["state"] == "later", "answering the first does not open another one the same day"
    _d, tomorrow = run(PR.propose(gas(ff, "Gas bill 3.pdf"), ctx, st, now=NOW + 86400))
    assert tomorrow["state"] == "open"


def test_the_correspondent_is_not_stored_in_clear(world):
    ff, st = world
    _d, card = run(PR.propose(gas(ff), ctx_of(ff, st), st, now=NOW))
    answer(ff, st, card, "other", space="houses", folder=WORKS, always=True)
    blob = b"".join(p.read_bytes() for p in pathlib.Path(st.dir).glob("filing_cards.sqlite*"))
    assert b"energy example" not in blob.lower() and b"Energy Example" not in blob
    cand = st.rule_candidates("alice")[0]
    assert cand["correspondent"] == "energy example" and cand["correspondent_key"] and cand["correspondent_key"] != "energy example"


def auto_world(world, monkeypatch):
    ff, st = world
    monkeypatch.setattr(S, "gate_passed", lambda p, s: True)                       # the gate is slice 4's: here it is just open
    asyncio.run(S.put("alice", {"modes": {"by_space_source": {"houses:inbox": "auto"}}}, "app"))
    monkeypatch.setenv("FILING_MODE", "live")
    return ff, st


def test_the_filer_files_by_itself_only_when_live_auto_and_the_folder_was_used_before(world, monkeypatch):
    ff, st = auto_world(world, monkeypatch)
    ctx = ctx_of(ff, st)
    first = gas(ff, "Gas bill 1.pdf")
    res = run(W.scan(ff, ctx, st, now=NOW))
    assert res.filed == 0 and res.cards == 1, "the first filing into a folder always asks"
    card = st.list("alice", ("open",))[0]
    assert answer(ff, st, card, "approve").ok and ff.items["houses"][first.uid]["parent"] == BILLS
    second = gas(ff, "Gas bill 2.pdf")
    ff.items["houses"][second.uid]["mtime"] = NOW - 3600
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.filed == 1 and res.cards == 0
    assert ff.items["houses"][second.uid]["parent"] == BILLS
    row = [r for r in st.log.rows("alice") if r["item_uid"] == second.uid][0]
    assert row["decided_by"].startswith("rule:") and row["mode"] == "auto" and row["state"] == "done", "logged, undoable, not a person's tap"
    assert len(st.list("alice", ("open", "later"))) == 0
    # not live: the same item becomes a card, nothing moves
    monkeypatch.setenv("FILING_MODE", "propose")
    third = gas(ff, "Gas bill 3.pdf")
    ff.items["houses"][third.uid]["mtime"] = NOW - 3600
    res = run(W.scan(ff, ctx_of(ff, st), st, now=NOW))
    assert res.filed == 0 and res.cards == 1 and ff.items["houses"][third.uid]["parent"] == INB
