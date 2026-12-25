# SPDX-License-Identifier: MPL-2.0
"""The weekly «sistemiamo» session (SPEC §999.5): the order of the steps, groups with fingerprints, the timer and its closure, «stop», skipping changes
nothing, rule candidates written only by the space owner, and renames only here. Invented names only."""

# ruff: noqa: F811

from assist.filing import audit as A, decide as D, executor as X, policy as P, proposer as PR, session as SS
from conftest import bearer
from test_filing_audit import seed as seed_tree
from test_filing_cards import BILLS, INB, NOW, WORKS, gas, run, web, world  # noqa: F401  (world and web are fixtures shared from the cards tests)



A_ = bearer("sbmcp_alice")


def later(ff, st, n, *, names=None, sender="billing@energy.example.org", doc_type="invoice", ctx=None):
    ctx = ctx or run(PR.load_context(ff, "alice", st.log, now=NOW))
    out = []
    for i in range(n):
        item = gas(ff, (names or [f"Gas bill {i}.pdf"] * n)[i])
        item = D.Item(**{**item.__dict__, "sender": sender, "doc_type": doc_type})
        _d, card = run(PR.propose(item, ctx, st, now=NOW))
        st.set_state("alice", card["id"], "later", now=NOW)
        out.append(card)
    return out


def session(st, minutes=5, now=NOW):
    return SS.start(st, "alice", minutes, now)


def step(ff, st, sess, now=NOW):
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    return SS.next_step(st, ctx, "alice", sess, now), ctx


def answer(ff, st, sess, st_, ctx, action, items=None, **kw):
    ex = X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get)
    return run(SS.answer(st, ctx, ex, "alice", sess, st_["id"], action, {i["id"]: i["fp"] for i in (items if items is not None else st_.get("items", []))}, now=NOW, **kw))


def test_the_order_singles_then_groups_then_rules_then_one_audit_batch_then_closure(world):
    ff, st = world
    ids = seed_tree(ff)
    group = later(ff, st, 3, names=["Gas bill A.pdf", "Gas bill B.pdf", "Gas bill C.pdf"])
    single = later(ff, st, 1, names=["Quote roof.pdf"], sender="office@builder.example.org", doc_type="quote")[0]
    st.note_correction("alice", group[0], "houses", WORKS, always=True, now=NOW)
    run(A.run(ff, run(PR.load_context(ff, "alice", st.log, now=NOW)), st, "2026-W52", NOW))
    sess = session(st)
    seen = []
    for _ in range(8):
        s, ctx = step(ff, st, sess)
        if s.get("closed"):
            break
        seen.append(s["kind"])
        answer(ff, st, sess, s, ctx, "skip")
        sess = SS._sess_row(st, "alice", sess["id"])
    assert seen == ["card", "group", "rule", "audit"], seen
    s, _ = step(ff, st, sess)
    assert s["closed"] and s["left"] > 0 and "left for another time" in s["message"] and "items" not in s, "a sentence and a count, never a list"
    assert st.get("alice", single["id"])["state"] == "later", "skipping changes nothing: it stays for next week"
    assert ff.items["houses"][ids["code"]]["name"] == "001 Gas bill January (2).pdf", "nothing was renamed by skipping"


def test_a_group_is_one_tap_with_every_item_listed_by_name_and_fingerprint(world):
    ff, st = world
    cards = later(ff, st, 3, names=["Gas bill A.pdf", "Gas bill B.pdf", "Gas bill C.pdf"])
    sess = session(st)
    s, ctx = step(ff, st, sess)
    assert s["kind"] == "group" and [i["name"] for i in s["items"]] == ["Gas bill A.pdf", "Gas bill B.pdf", "Gas bill C.pdf"] and all(len(i["fp"]) == 16 for i in s["items"])
    assert s["folder"] == ["Bills"] and s["seconds_left"] == 300
    # one item changed since the person looked: its fingerprint no longer matches, it is refused, the others are done
    items = [dict(i) for i in s["items"]]
    items[1]["fp"] = "0" * 16
    out = answer(ff, st, sess, s, ctx, "yes", items)
    assert (out.done, out.refused) == (2, 1)
    moved = sorted(i["name"] for u, i in ff.items["houses"].items() if i["parent"] == BILLS and not i["is_dir"])
    assert moved == ["Gas bill A.pdf", "Gas bill C.pdf"]
    assert st.get("alice", cards[1]["id"])["state"] == "later"


def test_a_yes_with_no_fingerprints_does_nothing(world):
    ff, st = world
    later(ff, st, 2, names=["Gas bill A.pdf", "Gas bill B.pdf"])
    sess = session(st)
    s, ctx = step(ff, st, sess)
    out = answer(ff, st, sess, s, ctx, "yes", [])
    assert out.done == 0 and not [c for c in ff.calls if c[0] == "ops"]


def test_the_timer_closes_the_session_with_a_sentence_and_stop_ends_it_at_any_moment(world):
    ff, st = world
    later(ff, st, 2, names=["Gas bill A.pdf", "Gas bill B.pdf"], sender="a@x.example.org")
    sess = session(st, minutes=5)
    late = NOW + 301
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    s = SS.next_step(st, ctx, "alice", sess, late, lang="it")
    assert s["closed"] and s["message"] == "Per oggi basta così. Ne restano 2 per un'altra volta." and s["seconds_left"] == 0
    s2, ctx2 = step(ff, st, sess)
    assert not s2.get("closed")
    answer(ff, st, sess, s2, ctx2, "stop")
    assert SS.open_session(st, "alice") is None
    again = session(st, now=NOW + 400)
    assert again["id"] != sess["id"], "a new session is a new timer"
    assert SS.start(st, "alice", 5, NOW + 410)["id"] == again["id"], "starting twice is the same session"
    ff2 = SS.next_step(st, ctx, "alice", {**again, "state": "closed"}, NOW)
    assert ff2["closed"]


def test_nothing_left_says_so_in_one_sentence(world):
    ff, st = world
    sess = session(st)
    s, _ = step(ff, st, sess)
    assert s["closed"] and s["left"] == 0 and s["message"] == "All tidy, for now."


def test_renames_happen_only_in_the_session_and_only_with_the_fingerprint(world):
    ff, st = world
    ids = seed_tree(ff)
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    run(A.run(ff, ctx, st, "2026-W52", NOW))
    ex = X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get)
    assert run(ex.rename_item("houses", ids["code"], "Gas bill January.pdf", approved=False)).code == "needs_tap", "the filer never renames by itself"
    assert ff.items["houses"][ids["code"]]["name"] == "001 Gas bill January (2).pdf"
    sess = session(st)
    s, ctx = step(ff, st, sess)
    assert s["kind"] == "audit" and {i["kind"] for i in s["items"]} >= {"rename", "move", "duplicate"}
    out = answer(ff, st, sess, s, ctx, "yes", [])
    assert out.done == 0 and ff.items["houses"][ids["code"]]["name"] == "001 Gas bill January (2).pdf", "no fingerprint, no rename"
    sess = SS._sess_row(st, "alice", sess["id"])
    out = run(SS.answer(st, ctx, X.Executor(ff, st.log, "alice", now=lambda: NOW, inbox_of=ctx.inbox.get), "alice", {**sess, "asked": "[]"}, s["id"], "yes",
                        {i["id"]: i["fp"] for i in s["items"]}, now=NOW))
    assert out.done >= 3
    assert ff.items["houses"][ids["code"]]["name"] == "Gas bill January.pdf" and ff.items["houses"][ids["caps"]]["name"] == "Electricity bill.pdf"
    assert ff.items["houses"][ids["mis"]]["parent"] == BILLS, "the misplaced file went to Bills"
    rows = [r for r in st.log.rows("alice") if r["kind"] == "rename"]
    assert rows and rows[0]["decided_by"] == "person"
    for r in rows:
        assert run(ex.undo(r["id"])).ok, "a rename is undone by the original name in the log"
    assert ff.items["houses"][ids["code"]]["name"] == "001 Gas bill January (2).pdf" and ff.items["houses"][ids["caps"]]["name"] == "ELECTRICITY BILL.pdf"
    assert not [a for a in st.audit_open("alice") if a["kind"] in ("move", "rename")], "done items leave the batch"


def test_a_no_on_the_audit_batch_declines_it_and_a_rule_no_keeps_a_habit(world):
    ff, st = world
    group = later(ff, st, 1, names=["Gas bill A.pdf"])
    st.note_correction("alice", group[0], "houses", WORKS, always=True, now=NOW)
    seed_tree(ff)
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    run(A.run(ff, ctx, st, "2026-W52", NOW))
    sess = session(st)
    seen = {}
    for _ in range(6):
        s, ctx = step(ff, st, sess)
        if s.get("closed"):
            break
        seen[s["kind"]] = s
        answer(ff, st, sess, s, ctx, "no")
        sess = SS._sess_row(st, "alice", sess["id"])
    assert "rule" in seen and "audit" in seen
    assert st.rule_candidates("alice") == [], "«no» keeps it as a habit: it is not asked again"
    assert not st.audit_open("alice")
    assert seen["rule"]["domain"] == "energy.example.org" and seen["rule"]["folder"] == ["Works"]


def test_a_yes_on_a_rule_writes_a_learned_rule_through_the_owner_writer(world):
    ff, st = world
    group = later(ff, st, 1, names=["Gas bill A.pdf"])
    st.note_correction("alice", group[0], "houses", WORKS, always=True, now=NOW)
    sess = session(st)
    s, ctx = step(ff, st, sess)
    assert s["kind"] == "card"
    answer(ff, st, sess, s, ctx, "skip")
    sess = SS._sess_row(st, "alice", sess["id"])
    s, ctx = step(ff, st, sess)
    assert s["kind"] == "rule" and s["space"] == "houses"
    written = []

    async def writer(cand, person):
        written.append((cand, person))
    out = answer(ff, st, sess, s, ctx, "yes", rule_writer=writer)
    assert out.done == 1 and written[0][1] == "alice" and st.rule_candidates("alice") == []
    rule = SS.learned_rule(written[0][0], "alice", WORKS, "2026-12-25", ["r1", "r2"])
    assert rule["origin"] == "learned" and rule["approved_by"] == "alice" and rule["id"] == "learned-1"
    assert rule["when"] == {"doc_type": ["invoice"], "sender_domain": ["energy.example.org"]} and rule["then"] == {"folder": WORKS}
    pol = dict(ff.pols["houses"])
    pol["rules"] = list(pol["rules"]) + [rule]
    assert P.validate(pol)["rules"][-1]["id"] == "learned-1", "it is a valid rule of the schema"


# ── the routes ──────────────────────────────────────────────────────────────

def test_the_routes_walk_a_session_and_only_the_owner_writes_a_rule(client, web):
    ff, st = web
    cards = later(ff, st, 1, names=["Gas bill A.pdf"])
    r = client.get("/v1/filing/session", headers=A_).json()
    assert r["waiting"]["cards"] == 1 and r["session"] is None and r["minutes"] == 5
    started = client.post("/v1/filing/session/start", headers=A_).json()["session"]
    assert started["kind"] == "card" and started["seconds_left"] > 290
    sid = started["session"]
    bad = client.post(f"/v1/filing/session/{sid}/answer", json={"step": started["id"], "action": "explode"}, headers=A_)
    assert bad.status_code == 422
    assert client.post(f"/v1/filing/session/{sid}/answer", json={"step": started["id"], "action": "yes"}, headers=bearer("sbmcp_bob")).status_code == 404
    assert client.post(f"/v1/filing/session/{sid}/answer", json={"step": started["id"], "action": "yes"}, headers=bearer("sbmcp_agent")).status_code == 403
    ok = client.post(f"/v1/filing/session/{sid}/answer", json={"step": started["id"], "action": "yes", "items": started["items"]}, headers=A_).json()
    assert ok["done"] == 1 and ok["session"]["closed"] is True and ok["session"]["message"] == "All tidy, for now."
    assert ff.items["houses"][next(u for u, i in ff.items["houses"].items() if i["name"] == "Gas bill A.pdf")]["parent"] == BILLS
    assert st.get("alice", cards[0]["id"])["state"] == "approved"


def test_a_rule_in_a_space_the_person_does_not_own_is_a_403_and_the_candidate_stays(client, web):
    ff, st = web
    card = later(ff, st, 1, names=["Gas bill A.pdf"])[0]
    st.note_correction("alice", card, "family", "1b000000-0000-0000-0000-000000000006", always=True, now=NOW)
    st.set_state("alice", card["id"], "kept", now=NOW)
    sid = client.post("/v1/filing/session/start", headers=A_).json()["session"]
    assert sid["kind"] == "rule" and sid["space"] == "family"
    r = client.post(f"/v1/filing/session/{sid['session']}/answer", json={"step": sid["id"], "action": "yes"}, headers=A_)
    assert r.status_code == 403 and r.json()["error"]["code"] == "filing.owner_only"
    assert len(st.rule_candidates("alice")) == 1 and not [c for c in ff.calls if c[0] == "put" and c[3] == P.FILE_NAME]


# ── after review: a warned document is never part of a group ────────────────

def test_legal_letters_are_never_grouped_and_need_an_explicit_anyway(world):
    ff, st = world
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    cards = []
    for i in range(3):
        u = ff.add("houses", INB, f"Letter {i} from the lawyer.pdf", b"l%d" % i)
        item = D.Item(source="inbox", name=f"Letter {i} from the lawyer.pdf", space_from="houses", doc_type="lawyer_letter", sender="office@lawfirm.example.org",
                      text="lawyer court dispute family documents", uid=u)
        _d, card = run(PR.propose(item, ctx, st, now=NOW))
        assert "sensitive_shared" in card["must_ask"]
        st.set_state("alice", card["id"], "later", now=NOW)
        cards.append(card)
    sess = session(st)
    seen = []
    for _ in range(3):
        s, ctx2 = step(ff, st, sess)
        assert s["kind"] == "card" and s["warning"] and s["default"] == "keep" and s["items"][0]["needs_anyway"] is True, "one step each, with its warning"
        seen.append(s["id"])
        out = answer(ff, st, sess, s, ctx2, "yes")
        assert out.done == 0 and out.detail == "sensitive_shared", "a plain yes moves nothing"
        assert st.get("alice", s["id"])["state"] == "later"
        out = answer(ff, st, sess, s, ctx2, "yes", anyway=True)
        assert out.done == 1
        sess = SS._sess_row(st, "alice", sess["id"])
    assert len(set(seen)) == 3


def test_the_session_route_passes_anyway_only_when_it_is_a_real_true(client, web):
    ff, st = web
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    u = ff.add("houses", INB, "Letter from the lawyer.pdf", b"l")
    item = D.Item(source="inbox", name="Letter from the lawyer.pdf", space_from="houses", doc_type="lawyer_letter", text="lawyer court dispute family documents", uid=u)
    _d, card = run(PR.propose(item, ctx, st, now=NOW))
    sess = client.post("/v1/filing/session/start", headers=A_).json()["session"]
    body = {"step": sess["id"], "action": "yes", "items": sess["items"]}
    r = client.post(f"/v1/filing/session/{sess['session']}/answer", json={**body, "anyway": "true"}, headers=A_).json()
    assert r["done"] == 0 and ff.items["houses"][u]["parent"] == INB
    r = client.post(f"/v1/filing/session/{sess['session']}/answer", json={**body, "anyway": True}, headers=A_).json()
    assert r["done"] == 1 and st.get("alice", card["id"])["state"] == "approved"
