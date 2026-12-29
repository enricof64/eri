# SPDX-License-Identifier: MPL-2.0
"""SPEC §36.9: shared task lists for a household — one-step household lists
with pending shares, who did what, assignment, opt-in batched notifications
on each member's OWN devices, ERI's tools by list/person name, isolation.

Fictional users on a fake Nextcloud: `owner` (primary, nothing linked),
`alice` and `bob` (linked), `carol` (links later), `dave` (linked, never a
member), `team` (shared account), `bot` (agent). No network.
"""
import asyncio
import json
import time


from conftest import bearer


from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

A, B, C, D = (bearer(f"sbmcp_{u}") for u in ("alice", "bob", "carol", "dave"))


def run(coro):
    return asyncio.run(coro)


def _lists(client, h):
    r = client.get("/v1/tasks/lists", headers=h)
    assert r.status_code == 200, r.text
    return {x["name"]: x for x in r.json()["lists"]}


def _household(client, h=A, **kw):
    body = {"name": "Casa", "members": ["bob"], **kw}
    r = client.post("/v1/tasks/shared-lists", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── household lists and pending shares ─────────────────────────────────────

def test_people_lists_only_humans_with_link_state(client, home):
    d = client.get("/v1/tasks/people", headers=A).json()
    assert d["me"] == {"user_id": "alice", "is_admin": True, "can_share": True}
    ppl = {p["user_id"]: p["linked"] for p in d["people"]}
    assert ppl == {"owner": False, "bob": True, "carol": False, "dave": True}   # no team, no bot
    assert next(p for p in d["people"] if p["user_id"] == "bob")["initials"] == "BO"


def test_household_list_in_one_step_and_pending_share(client, home):
    out = _household(client, members=["bob", "carol"], notify=True)
    assert out["members"] == [{"user_id": "alice", "status": "owner"}, {"user_id": "bob", "status": "shared"},
                              {"user_id": "carol", "status": "pending"}]
    casa = out["list"]
    assert casa["shared_out"] and casa["notify"] is True and casa["key"]
    ms = {m["user_id"]: m for m in casa["members"]}
    assert ms["alice"]["owner"] and ms["bob"]["write"] and ms["carol"]["pending"]
    assert ms["alice"]["initials"] == "AR"
    stored = next(c for c in home.server.cals if c.owner == "alice" and c.name == "Casa")
    assert stored.shares == {"bob": True}

    # Bob sees it right away, same key, members, write access, notify off (his choice)
    b = _lists(client, B)["Casa"]
    assert b["shared"] and not b["readonly"] and b["owner"] == "Alice Rossi"
    assert b["key"] == casa["key"] and b["notify"] is False
    assert {m["user_id"] for m in b["members"]} == {"alice", "bob", "carol"}

    # Carol links her Nextcloud later: the pending share is applied when she opens the app
    assert client.get("/v1/tasks/lists", headers=C).status_code == 503
    home.link("carol", "pc")
    assert client.get("/v1/tasks/status", headers=C).json()["configured"]
    cl = _lists(client, C)
    assert "Casa" in cl and cl["Casa"]["key"] == casa["key"] and not cl["Casa"]["readonly"]
    assert stored.shares == {"bob": True, "carol": True}
    s = client.get(f"/v1/tasks/lists/{casa['id']}/shares", headers=A).json()
    assert s["pending"] == [] and {x["user_id"] for x in s["shares"]} == {"bob", "carol"}


def test_pending_share_applied_by_the_worker(client, home):
    from assist.tasks import shared
    out = _household(client, members=["carol"])
    assert out["members"][1]["status"] == "pending"
    assert run(shared.apply_pending()) == 0          # not linked yet: stays pending
    home.link("carol", "pc")
    assert run(shared.apply_pending()) == 1
    assert run(shared.apply_pending()) == 0
    assert next(c for c in home.server.cals if c.name == "Casa").shares == {"carol": True}


def test_share_when_linked_from_the_share_screen(client, home):
    lid = _lists(client, A)["Inbox"]["id"]
    r = client.put(f"/v1/tasks/lists/{lid}/shares/carol", headers=A, json={"write": True})
    assert r.status_code == 409                        # unchanged default
    r = client.put(f"/v1/tasks/lists/{lid}/shares/carol", headers=A, json={"write": True, "when_linked": True})
    assert r.status_code == 202 and r.json()["pending"] is True
    assert client.get(f"/v1/tasks/lists/{lid}/shares", headers=A).json()["pending"][0]["user_id"] == "carol"
    # removing it before she links drops the pending share
    assert client.delete(f"/v1/tasks/lists/{lid}/shares/carol", headers=A).json()["pending_removed"]
    home.link("carol", "pc")
    assert "Inbox" not in _lists(client, C)


def test_household_rules(client, home):
    r = client.post("/v1/tasks/shared-lists", headers=B, json={"name": "X", "members": ["alice"], "owner": "alice"})
    assert r.status_code == 403                                       # not admin
    for bad in (["team"], ["bot"], ["nobody"]):
        r = client.post("/v1/tasks/shared-lists", headers=A, json={"name": "X", "members": bad})
        assert r.status_code == 404, bad
    assert client.post("/v1/tasks/shared-lists", headers=A, json={"name": "X", "members": []}).status_code == 422
    assert client.post("/v1/tasks/shared-lists", headers=A,
                       json={"name": "X", "members": ["alice"]}).status_code == 422   # only yourself
    # an admin sets one up for Bob, owned by Bob, shared with herself
    out = _household(client, name="Spesa extra", owner="bob", members=["alice"])
    assert out["list"] == {"name": "Spesa extra", "key": out["list"]["key"]}       # not her list id
    assert next(c for c in home.server.cals if c.name == "Spesa extra").owner == "bob"
    assert _lists(client, A)["Spesa extra"]["shared"]
    # the owner must have a store that can share
    r = client.post("/v1/tasks/shared-lists", headers=A, json={"name": "X", "members": ["alice"], "owner": "carol"})
    assert r.status_code == 503


# ── who did what ────────────────────────────────────────────────────────────

def test_created_and_completed_by_persist_across_sync(client, home):
    casa = _household(client)["list"]
    t = client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Latte"}).json()
    assert t["created_by"] == "alice" and t["completed_by"] is None
    ics = next(c for c in home.server.cals if c.name == "Casa").objects[t["id"]][1]
    assert "X-ERI-CREATED-BY:alice" in ics

    bid = _lists(client, B)["Casa"]["id"]
    done = client.patch(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B, json={"done": True}).json()
    assert done["done"] and done["completed_by"] == "bob" and done["created_by"] == "alice"

    # another CalDAV client edits the title and keeps what it does not know
    cal = next(c for c in home.server.cals if c.name == "Casa")
    home.server.put_object(cal, t["id"], cal.objects[t["id"]][1].replace("SUMMARY:Latte", "SUMMARY:Latte intero"))
    sync = client.get("/v1/tasks/sync", headers=A).json()
    got = next(x for x in sync["changed"][casa["id"]] if x["id"] == t["id"])
    assert got["title"] == "Latte intero" and got["created_by"] == "alice" and got["completed_by"] == "bob"

    # reopened by a client that ignores X-ERI-COMPLETED-BY: nobody completed it
    home.server.put_object(cal, t["id"], cal.objects[t["id"]][1].replace("STATUS:COMPLETED", "STATUS:NEEDS-ACTION"))
    again = client.get(f"/v1/tasks/lists/{casa['id']}/tasks/{t['id']}", headers=A).json()
    assert again["done"] is False and again["completed_by"] is None and again["created_by"] == "alice"
    # reopened through ERI: the property goes away
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B, json={"done": True})
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B, json={"done": False})
    assert "X-ERI-COMPLETED-BY" not in cal.objects[t["id"]][1]
    # moving keeps who created it
    inbox = _lists(client, A)["Inbox"]["id"]
    mv = client.post(f"/v1/tasks/lists/{casa['id']}/tasks/{t['id']}/move", headers=A, json={"list_id": inbox})
    assert mv.json()["created_by"] == "alice"


# ── assignment ──────────────────────────────────────────────────────────────

def test_assignment_only_to_members_and_the_filter(client, home):
    from assist.tasks import service
    casa = _household(client, members=["bob", "carol"])["list"]
    lid = casa["id"]
    r = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A,
                    json={"title": "Bolletta", "due": "2030-01-01", "assigned_to": "bob"})
    assert r.status_code == 201 and r.json()["assigned_to"] == "bob"
    ics = next(c for c in home.server.cals if c.name == "Casa").objects[r.json()["id"]][1]
    assert "X-ERI-ASSIGNEE:bob" in ics and "ATTENDEE" not in ics
    for who in ("carol", "dave", "team", "nobody"):                  # pending, outsider, shared, unknown
        bad = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json={"title": "x", "assigned_to": who})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "tasks.invalid_assignee", who
    inbox = _lists(client, A)["Inbox"]["id"]
    bad = client.post(f"/v1/tasks/lists/{inbox}/tasks", headers=A, json={"title": "x", "assigned_to": "bob"})
    assert bad.status_code == 422                                      # not a shared list
    assert client.post(f"/v1/tasks/lists/{inbox}/tasks", headers=A,
                       json={"title": "mio", "assigned_to": "alice"}).status_code == 201
    mine = client.get("/v1/tasks/assigned", headers=B).json()["tasks"]
    assert [t["title"] for t in mine] == ["Bolletta"]
    assert client.get("/v1/tasks/assigned", headers=D).json()["tasks"] == []
    # Bob's brief has it under «assigned to you»; Alice's brief does not count Bob's job
    sb = run(service.summary("bob"))
    assert sb["assigned_to_me"][0]["title"] == "Bolletta" and sb["assigned_to_me"][0]["by"] == "Alice Rossi"
    assert sb["assigned_to_me"][0]["list"] == "Casa"
    sa = run(service.summary("alice"))
    assert sa["assigned_to_me"] == [] and sa["open_count"] == 1          # only «mio»
    # unassign
    u = client.patch(f"/v1/tasks/lists/{lid}/tasks/{r.json()['id']}", headers=A, json={"assigned_to": None})
    assert u.json()["assigned_to"] is None


def test_brief_section_assigned_to_you(client, fake, home, monkeypatch):
    from datetime import datetime
    from assist import jobs
    from assist.agenda import brief
    casa = _household(client)["list"]
    client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Bolletta", "assigned_to": "bob"})
    today = run(jobs._with_own_tasks("bob", {"events": []}, datetime.now().astimezone()))
    facts = jobs._briefing_facts(today, "", "", datetime.now().astimezone(), ["tasks"])
    assert facts["task_assegnati_a_te"] == ["Bolletta (lista Casa, da Alice Rossi)"]
    assert "Assegnati a te" in brief.fallback_short(facts)


# ── notifications ───────────────────────────────────────────────────────────

def test_notifications_only_other_members_opted_in_batched(client, home, monkeypatch):
    from assist.tasks import shared
    monkeypatch.setenv("TASKS_NOTIFY_BATCH_S", "300")
    casa = _household(client, members=["bob", "carol"])["list"]
    bid = _lists(client, B)["Casa"]["id"]
    # opt-in is per person: Bob turns it on for himself
    assert client.put(f"/v1/tasks/lists/{bid}/notify", headers=B, json={"enabled": True}).json()["notify"]
    assert _lists(client, B)["Casa"]["notify"] is True and _lists(client, A)["Casa"]["notify"] is False

    from assist import inbox
    seen = []
    real = shared.notify_mod.notify

    async def spy(*a, **kw):
        seen.append(kw)
        return await real(*a, **kw)
    monkeypatch.setattr(shared.notify_mod, "notify", spy)
    archived_before = len([r for r in inbox.list_for("bob")["results"] if r["source"] == "tasks:shared"])
    client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Latte"})
    assert len(home.pushes["bob"]) == 1
    # ERI Task owns shared-list alerts: no registration there means nothing, never an ERI Brain notification
    assert seen and seen[0]["app"] == "tasks" and seen[0]["app_fallback"] is False
    p = home.pushes["bob"][0]
    assert p["title"] == "Lista «Casa»" and p["body"] == "Alice Rossi ha aggiunto «Latte»"
    # SPEC §769: it goes out through notify(), so it is archived (once) like every other notification
    arch = [r for r in inbox.list_for("bob")["results"] if r["source"] == "tasks:shared"]
    assert len(arch) == archived_before + 1 and arch[0]["status"] == "delivered" and arch[0]["body"] == p["body"]
    # within 5 minutes: kept for the next batch
    t2 = client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A,
                     json={"title": "Pane", "assigned_to": "bob"}).json()
    assert len(home.pushes["bob"]) == 1
    assert run(shared.sweep(time.time() + 10)) == 0
    assert run(shared.sweep(time.time() + 301)) == 1
    assert len(home.pushes["bob"]) == 2
    assert home.pushes["bob"][1]["body"] == "Alice Rossi ha aggiunto «Pane»\nAlice Rossi ha assegnato «Pane» a te"
    # Bob's own actions never notify Bob; Alice did not opt in; Carol (pending), Dave (outsider) nothing
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t2['id']}", headers=B, json={"done": True})
    run(shared.sweep(time.time() + 1000))
    assert len(home.pushes["bob"]) == 2
    assert home.pushes["alice"] == home.pushes["carol"] == home.pushes["dave"] == []
    # Alice opts in: Bob's completion reaches her
    aid = casa["id"]
    client.put(f"/v1/tasks/lists/{aid}/notify", headers=A, json={"enabled": True})
    t3 = client.post(f"/v1/tasks/lists/{bid}/tasks", headers=B, json={"title": "Uova"}).json()
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t3['id']}", headers=B, json={"done": True})
    run(shared.sweep(time.time() + 1000))
    bodies = [x["body"] for x in home.pushes["alice"]]
    assert bodies == ["Bob ha aggiunto «Uova»", "Bob ha completato «Uova»"]
    # a plain edit (title) is not news
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t3['id']}", headers=B, json={"title": "Uova bio"})
    run(shared.sweep(time.time() + 2000))
    assert len(home.pushes["alice"]) == 2


def test_notifications_go_only_to_own_devices(client, home, tmp_path):
    """The route is the recipient's OWN app registrations (checkins.own_route):
    no registration → nothing is sent (nobody else's device gets it)."""
    from assist.tasks import shared
    casa = _household(client)["list"]
    bid = _lists(client, B)["Casa"]["id"]
    client.put(f"/v1/tasks/lists/{bid}/notify", headers=B, json={"enabled": True})
    regs = json.loads((tmp_path / "push.json").read_text())
    regs["registrations"] = [r for r in regs["registrations"] if r["user_id"] != "bob"]
    (tmp_path / "push.json").write_text(json.dumps(regs))
    from assist import push
    push.reset()
    client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Latte"})
    run(shared.sweep(time.time() + 1000))
    assert all(v == [] for v in home.pushes.values())
    # a shared account or an agent is never a recipient even if events were forged
    for who in ("team", "bot"):
        shared.set_notify(who, casa["key"], True)
        run(shared.record_event(casa["key"], "Casa", who, "alice", "added", "x"))
    assert all(v == [] for v in home.pushes.values())


def test_notify_pref_needs_a_shared_list(client, home):
    lid = _lists(client, A)["Inbox"]["id"]
    assert client.put(f"/v1/tasks/lists/{lid}/notify", headers=A, json={"enabled": True}).status_code == 409
    assert client.put(f"/v1/tasks/lists/{lid}/notify", headers=A, json={"enabled": "si"}).status_code == 422


# ── isolation ───────────────────────────────────────────────────────────────

def test_non_members_never_see_the_list(client, home):
    casa = _household(client)["list"]
    client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Segreto"})
    assert "Casa" not in _lists(client, D)
    sync = client.get("/v1/tasks/sync", headers=D).json()
    assert all("Segreto" not in json.dumps(v) for v in sync["changed"].values())
    # Alice's list id is outside Dave's home: 404, for tasks, notify and shares
    assert client.get(f"/v1/tasks/lists/{casa['id']}/tasks", headers=D).status_code == 404
    assert client.put(f"/v1/tasks/lists/{casa['id']}/notify", headers=D, json={"enabled": True}).status_code == 404
    assert client.get(f"/v1/tasks/lists/{casa['id']}/shares", headers=D).status_code in (404, 502)
    assert "Segreto" not in _tool("task_list", "dave", {})
    assert "Nessuna lista condivisa" in _tool("task_list", "dave", {"shared_with": "Alice"})


# ── ERI's tools ─────────────────────────────────────────────────────────────

def _tool(name, user, args):
    ctx = ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t", declared_scope=user),
                      user_text="", turn_id="t1")
    return run(REGISTRY[name].handler(ctx, args))


def test_tools_resolve_shared_lists_and_people(client, home):
    _household(client, members=["bob", "carol"])
    home.link("carol", "pc")
    _lists(client, C)                                                   # applies Carol's pending share
    out = _tool("task_add", "bob", {"title": "Latte", "list": "lista Casa"})
    assert out.startswith("Task creato: [") and "· Casa" in out
    ref = out.split("[", 1)[1].split("]", 1)[0]
    listing = _tool("task_list", "bob", {"shared_with": "Alice"})
    assert f"[{ref}] Latte" in listing
    assert "Latte" in _tool("task_list", "alice", {"shared_with": "bob"})
    assert "aggiunto da Bob" in _tool("task_list", "alice", {"list": "Casa"})
    # «assegna a Alice»
    upd = _tool("task_update", "bob", {"id": ref, "assign_to": "Alice"})
    assert "→ Alice Rossi" in upd
    assert "Latte" in _tool("task_list", "alice", {"assigned": "me"})
    assert "Nessun task" in _tool("task_list", "bob", {"assigned": "me"})
    # assign without a list: the one list shared with that person
    made = _tool("task_add", "alice", {"title": "Pagare gas", "assign_to": "Carol"})
    assert "→ Carol" in made and "· Casa" in made
    # not a member / not a shared list: a clear sentence
    assert "non è fra i membri" in _tool("task_update", "bob", {"id": ref, "assign_to": "Dave"})
    own = _tool("task_add", "bob", {"title": "Mio"})
    own_ref = own.split("[", 1)[1].split("]", 1)[0]
    assert "solo in una lista condivisa" in _tool("task_update", "bob", {"id": own_ref, "assign_to": "Alice"})
    assert "Non conosco" in _tool("task_list", "bob", {"shared_with": "Zorro"})
    # unassign
    assert "→" not in _tool("task_update", "bob", {"id": ref, "assign_to": "nessuno"})
