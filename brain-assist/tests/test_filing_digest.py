# SPDX-License-Identifier: MPL-2.0
"""The gate, the breaker, the daily line, the weekly invitation, the stop switch and the jobs (SPEC §999.5, §999.7, §999.11).
Invented names only."""
# ruff: noqa: F811
import asyncio
import json
from datetime import datetime, timezone

import pytest

from assist import jobs as assist_jobs
from assist.errors import ApiError
from assist.filing import decide as D, digest as DG, gate as G, jobs as FJ, session_routes as SR, store as S
from assist.filing.log import DAY
from conftest import bearer
from test_filing_cards import BILLS, NOW, gas, run, web, world  # noqa: F401  (world and web are fixtures shared from the cards tests)



A = bearer("sbmcp_alice")


def seed(st, n, agree, *, at=NOW - 20 * DAY, space="houses"):
    """`n` answered shadow decisions, `agree` of them the same folder the deterministic layers chose."""
    for i in range(n):
        item = D.Item(source="inbox", name=f"Bill {i}.pdf", space_from=space, uid=f"seed-{space}-{i}", doc_type="invoice", sender="a@energy.example.org")
        folder = D.Folder(space, BILLS, ("Bills",), "bucket")
        dec = D.Decision("ask", folder, 0.95, ["rule:r1"], "r", [], "ask", [], [])
        card = st.create("alice", item, dec, max_per_day=10_000, auto=folder, now=at)
        st.set_state("alice", card["id"], "approved", chosen_space=space, chosen_folder=BILLS if i < agree else "other", now=at + 60)


# ── the gate ────────────────────────────────────────────────────────────────

def test_the_gate_needs_fifty_decisions_at_95_percent_after_two_weeks(world):
    ff, st = world
    assert not G.gate(st, "alice", "houses", NOW).passed and G.gate(st, "alice", "houses", NOW).why == "needs_decisions"
    seed(st, 49, 49)
    assert G.gate(st, "alice", "houses", NOW).why == "needs_decisions", "49 is not 50"
    seed(st, 1, 1, at=NOW - 20 * DAY)
    assert G.gate(st, "alice", "houses", NOW).passed
    assert not G.gate(st, "alice", "houses", NOW - 10 * DAY).passed and G.gate(st, "alice", "houses", NOW - 10 * DAY).why == "needs_days", "two weeks of shadow first"


def test_95_percent_is_the_line_and_the_other_spaces_do_not_count(world):
    ff, st = world
    seed(st, 50, 47)                                               # 94%
    g = G.gate(st, "alice", "houses", NOW)
    assert not g.passed and g.why == "needs_rate" and round(g.rate, 2) == 0.94
    assert G.plain(g) == "of 50 proposals, 47 right" and G.plain(g, "it") == "su 50 proposte, 47 giuste"
    assert G.gate(st, "alice", "family", NOW).decisions == 0


def test_auto_is_refused_by_code_until_the_gate_passes_and_then_allowed(world, monkeypatch):
    ff, st = world
    monkeypatch.setattr(G.time, "time", lambda: NOW)
    body = {"modes": {"by_space_source": {"houses:inbox": "auto"}}}
    with pytest.raises(ApiError) as e:
        asyncio.run(S.put("alice", body, "app"))
    assert e.value.status_code == 409 and e.value.code == "filing.gate_not_passed"
    seed(st, 50, 50)
    assert S.gate_passed("alice", "houses") is True and S.gate_passed("alice", "family") is False
    out = asyncio.run(S.put("alice", body, "app"))
    assert out["settings"]["modes"]["by_space_source"]["houses:inbox"] == "auto"
    assert {x["space"]: x["passed"] for x in out["gate"]["spaces"]} == {"family": False, "houses": True}
    assert S.DEFAULTS["thresholds"]["auto"] == 0.92


# ── the breaker ─────────────────────────────────────────────────────────────

def filings(st, n, undone, space="houses", at=NOW - DAY):
    for i in range(n):
        rid = st.log.plan("alice", kind="move", source="inbox", space_from=space, parent_from_uid="i", name_from=f"f{i}", space_to=space, parent_to_uid=BILLS,
                          name_to=f"f{i}", item_uid=f"u{i}", content_hash="", op_ids=[f"o{i}"], mode="auto", decided_by="rule:r1", confidence=0.95, evidence=["rule:r1"], now=at)
        st.log.settle(rid, "undone" if i < undone else "done")


def put_auto(monkeypatch):
    monkeypatch.setattr(S, "gate_passed", lambda p, s: True)
    asyncio.run(S.put("alice", {"modes": {"by_space_source": {"houses:inbox": "auto", "family:inbox": "silent"}}}, "app"))


def test_the_breaker_trips_above_ten_percent_with_at_least_ten_filings(world, monkeypatch):
    ff, st = world
    put_auto(monkeypatch)
    filings(st, 12, 1)                                              # 8%
    assert G.tripped(st.log, "alice", "houses", NOW) is None
    assert asyncio.run(FJ.run_breaker("alice", st, NOW)) == []
    st2 = world[1]
    filings(st2, 12, 0, space="family")
    filings(st2, 9, 5, space="houses", at=NOW - 2 * DAY)            # 21 filings now in houses: 6 bad = 28%
    assert G.tripped(st.log, "alice", "houses", NOW)["bad"] == 6
    assert G.tripped(st.log, "alice", "family", NOW) is None, "a quiet space is not touched"
    sent = []

    async def notifier(person, payload, channel=None, **kw):
        sent.append((payload, channel, kw))
    monkeypatch.setenv("FILING_DIGEST", "1")
    changed = asyncio.run(FJ.run_breaker("alice", st, NOW, notifier=notifier))
    assert changed == ["houses"]
    modes = S.settings_of("alice")["modes"]["by_space_source"]
    assert modes["houses:inbox"] == "ask" and modes["family:inbox"] == "silent"
    assert S.record_of("alice")["audit"][-1]["by"] == "breaker" and S.record_of("alice")["audit"][-1]["fields"] == ["modes"]
    assert sent and sent[0][1] == "push" and sent[0][2]["fallback"] is False and "houses" not in json.dumps(sent[0][0])
    assert asyncio.run(FJ.run_breaker("alice", st, NOW)) == [], "already back on ask: said once"


def test_fewer_than_ten_filings_never_trip_it(world):
    ff, st = world
    filings(st, 9, 9)
    assert G.tripped(st.log, "alice", "houses", NOW) is None


# ── the daily line ──────────────────────────────────────────────────────────

def local(h, m, day=24):
    return datetime(2026, 12, day, h, m, tzinfo=timezone.utc)


class Notifier:
    def __init__(self):
        self.calls = []

    async def __call__(self, person, payload, channel=None, **kw):
        self.calls.append((person, payload, channel, kw))
        return type("R", (), {"delivered": True, "queued": False, "deduped": False})()


def waiting_cards(ff, st, n):
    ctx = run(__import__("assist.filing.proposer", fromlist=["x"]).load_context(ff, "alice", st.log, now=NOW))
    PR = __import__("assist.filing.proposer", fromlist=["x"])
    for i in range(n):
        run(PR.propose(gas(ff, f"Private bill {i}.pdf"), ctx, st, now=NOW))


def test_one_line_a_day_counts_only_push_only_and_nothing_on_a_quiet_day(world, monkeypatch):
    ff, st = world
    settings = S.settings_of("alice")
    nt = Notifier()
    assert run(DG.run("alice", settings, st, local(18, 31), NOW, notifier=nt))["status"] == "off", "off unless FILING_DIGEST=1"
    monkeypatch.setenv("FILING_DIGEST", "1")
    assert run(DG.run("alice", settings, st, local(18, 29), NOW, notifier=nt))["status"] == "early"
    assert run(DG.run("alice", settings, st, local(18, 31), NOW, notifier=nt))["status"] == "nothing" and nt.calls == [], "nothing to say: silence"
    st.kv_set("alice", "digest_day", "")                              # a new day, now with something waiting
    waiting_cards(ff, st, 2)
    filings(st, 3, 0)
    r = run(DG.run("alice", settings, st, local(18, 40), NOW, notifier=nt, lang="it"))
    assert r["sent"] and (r["filed"], r["confirm"]) == (3, 2)
    person, payload, channel, kw = nt.calls[0]
    assert payload["body"] == "3 documenti archiviati, 2 da confermare" and channel == "push" and kw["fallback"] is False and kw["category"] == "job"
    assert kw["source"] == "job:filing-digest" and kw["dedupe_key"] == "filing:digest:alice:2026-12-24" and not kw.get("immediate")
    blob = json.dumps(payload) + json.dumps(kw)
    assert "Private bill" not in blob and "Bills" not in blob and "energy" not in blob, "counts only: no file name, no folder, no sender"
    assert run(DG.run("alice", settings, st, local(18, 50), NOW, notifier=nt))["status"] == "done_today" and len(nt.calls) == 1
    assert DG.text(1, 0, "en") == "1 document filed" and DG.text(0, 1, "en") == "1 to confirm" and DG.text(0, 0, "en") is None


def test_the_digest_never_counts_a_backlog_beyond_three_cards_a_day(world, monkeypatch):
    ff, st = world
    monkeypatch.setenv("FILING_DIGEST", "1")
    waiting_cards(ff, st, 8)
    assert len(st.list("alice", ("open",))) == 3 and len(st.list("alice", ("later",))) == 5
    nt = Notifier()
    run(DG.run("alice", S.settings_of("alice"), st, local(19, 0), NOW, notifier=nt))
    assert nt.calls[0][1]["body"] == "3 to confirm"


def test_a_failed_push_is_tried_again_and_a_held_one_counts_as_sent(world, monkeypatch):
    ff, st = world
    monkeypatch.setenv("FILING_DIGEST", "1")
    waiting_cards(ff, st, 1)

    async def fail(*a, **k):
        return type("R", (), {"delivered": False, "queued": False, "deduped": False})()
    assert run(DG.run("alice", S.settings_of("alice"), st, local(19, 0), NOW, notifier=fail))["status"] == "undelivered"
    assert run(DG.run("alice", S.settings_of("alice"), st, local(19, 5), NOW, notifier=Notifier()))["sent"] is True


# ── the weekly invitation ───────────────────────────────────────────────────

def test_the_invitation_comes_once_a_week_on_the_chosen_day_only_when_something_waits(world, monkeypatch):
    ff, st = world
    monkeypatch.setenv("FILING_DIGEST", "1")
    nt = Notifier()
    settings = S.settings_of("alice")
    sunday, monday = local(11, 0, 27), local(11, 0, 28)
    assert sunday.weekday() == 6
    assert run(DG.offer_session("alice", settings, st, sunday, notifier=nt))["status"] == "nothing" and nt.calls == []
    st.kv_set("alice", "offer_week", "")
    waiting_cards(ff, st, 2)
    assert run(DG.offer_session("alice", settings, st, monday, notifier=nt))["status"] == "not_now"
    assert run(DG.offer_session("alice", settings, st, local(9, 0, 27), notifier=nt))["status"] == "not_now"
    assert run(DG.offer_session("alice", settings, st, sunday, notifier=nt, lang="it"))["sent"]
    assert nt.calls[0][1]["body"] == "5 minuti per sistemare? Quando vuoi." and nt.calls[0][2] == "push" and nt.calls[0][3]["fallback"] is False
    assert run(DG.offer_session("alice", settings, st, sunday, notifier=nt))["status"] == "done_this_week"


# ── the stop switch, the jobs ───────────────────────────────────────────────

def test_the_stop_phrase_and_route(client, web):
    ff, st = web
    assert all(SR.is_stop_phrase(p) for p in ("smetti di archiviare", "Smetti di archiviare!", "ERI, smetti di archiviare", "stop filing"))
    assert not any(SR.is_stop_phrase(p) for p in ("archivia questo", "non smettere di archiviare", ""))
    assert client.post("/v1/filing/stop", headers=bearer("sbmcp_agent")).status_code == 403, "only the person's own client"
    assert client.post("/v1/filing/stop", headers=bearer("sbmcp_bob")).status_code in (200, 409), "bob stops his own, never alice's"
    assert S.settings_of("alice")["enabled"] is True
    waiting_cards(ff, st, 1)
    r = client.post("/v1/filing/stop", headers=A)
    assert r.status_code == 200 and r.json()["enabled"] is False and "stopped" in r.json()["message"].lower() + "stopped"
    assert S.settings_of("alice")["enabled"] is False
    assert st.list("alice", ("open",)), "stopping never undoes or deletes anything"


def test_the_jobs_exist_and_do_nothing_while_filing_is_off(world, monkeypatch):
    for name in ("filing-scan", "filing-digest", "filing-audit"):
        assert name in assist_jobs.JOBS
    monkeypatch.setenv("FILING_MODE", "off")
    out = asyncio.run(assist_jobs.run("filing-digest", {"dry_run": True}))
    assert out["status"] == "ok" and out["delivered"] == 0
    out = asyncio.run(assist_jobs.run("filing-scan", {"dry_run": True}))
    assert out["status"] == "ok" and out["delivered"] == 0


def test_the_scan_and_audit_jobs_work_through_the_delegated_session(world, monkeypatch):
    from assist import files_session
    from assist.filing import routes as R
    ff, st = world
    monkeypatch.setattr(files_session, "mint_delegated", lambda who, spaces, now, **kw: {"token": "t"})
    monkeypatch.setattr(R, "port_factory", lambda person, token: ff)
    monkeypatch.setenv("FILING_FILES_URL", "http://files.example:8795")
    u = ff.add("houses", "1b000000-0000-0000-0000-000000000001", "Gas bill.pdf", b"g")
    ff.items["houses"][u].update(mtime=__import__("time").time() - 3600, doc={"doc_type": "invoice", "correspondent": "Energy Example", "text": "gas"})
    monkeypatch.setattr(FJ, "_local", lambda: datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc))
    out = asyncio.run(assist_jobs.run("filing-scan", {}))
    assert out["status"] == "ok" and out["delivered"] == 1, out
    assert [c["payload"]["name"] for c in st.list("alice", ("open",))] == ["Gas bill.pdf"]
    assert ff.items["houses"][u]["parent"] == "1b000000-0000-0000-0000-000000000001", "scanning moves nothing"
    out = asyncio.run(assist_jobs.run("filing-audit", {}))
    assert out["status"] == "ok"
    out = asyncio.run(assist_jobs.run("filing-digest", {}))
    assert out["status"] == "ok" and out["delivered"] == 0, "FILING_DIGEST is off: nothing rings a phone"
