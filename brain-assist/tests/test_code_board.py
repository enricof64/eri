# SPDX-License-Identifier: AGPL-3.0-only
"""The session board over REST (SPEC §779.4, §779.7): a fake code-runner behind the proxy routes, and the
«Salva come…» export with its idempotency and space separation. Fictional people only."""
import json

import httpx

from assist.code import board_routes as br
from assist.code import service as svc

from test_code import APP, _create, code_env  # noqa: F401 - fixture

BOARD = {"type": "board", "rev": 3, "state": "paused", "running_card": None, "review_each": False,
         "subagents": {"on": False, "cap": 2}, "order": ["c_1", "c_2", "c_3"], "progress": {"done": 1, "total": 3},
         "cards": [
             {"id": "c_1", "n": 1, "title": "Schema", "prompt": "write the schema", "column": "done", "priority": "high",
              "result": "schema written", "blocked": None, "links": [{"kind": "commit", "ref": "abc1234"}]},
             {"id": "c_2", "n": 2, "title": "Handler", "prompt": "write the handler", "column": "blocked", "priority": "normal",
              "result": "", "blocked": {"reason": "failed", "text": "2 tests failed"}, "links": []},
             {"id": "c_3", "n": 3, "title": "Docs", "prompt": "document it", "column": "todo", "priority": "low",
              "result": "", "blocked": None, "links": []}]}


def test_items_map_the_cards():
    t = br.task_items(BOARD, "sid1234567")
    assert [x["uid"] for x in t] == ["board.sid1234567.c_1", "board.sid1234567.c_2", "board.sid1234567.c_3"]
    assert [x["done"] for x in t] == [True, False, False] and t[1]["labels"] == ["bloccata"]
    assert [x["priority"] for x in t] == [3, 0, 1] and "schema written" in t[0]["notes"]
    k = br.ticket_items(BOARD, "sid1")
    assert [x["key"] for x in k] == ["sid1/c_1", "sid1/c_2", "sid1/c_3"]      # one Idempotency-Key per card
    assert k[1]["body"]["labels"] == ["blocked"] and "2 tests failed" in k[1]["body"]["body"]
    assert k[0]["done"] is True and k[0]["links"] == [{"kind": "commit", "ref": "abc1234"}]


def test_space_separation():
    personal, work = {"space_id": None}, {"space_id": "sp_1"}
    assert br.space_rule(work, "task", True).startswith("export.space_forbidden")      # never into personal CalDAV
    assert br.space_rule(personal, "task", False) is None
    assert br.space_rule(personal, "project", False).startswith("export.cross_space")  # others can read a project
    assert br.space_rule(personal, "project", True) is None
    assert br.space_rule(work, "project", False) is None


def test_routes_proxy_the_runner(client, code_env, fake):  # noqa: F811
    sid = _create(client).json()["id"]
    seen = []

    def runner(req):
        seen.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path.endswith("/ops"):
            body = json.loads(req.content)
            if body["rev"] != 3:
                return httpx.Response(409, json={"error": {"code": "board.stale", "message": "changed"}})
            return httpx.Response(200, json={"rev": 4, "changed": [], "state": "running"})
        return httpx.Response(200, json=BOARD)

    fake.routes[f"GET runner/sessions/{sid}/board"] = runner
    fake.routes[f"POST runner/sessions/{sid}/board/ops"] = runner
    assert client.get(f"/v1/code/sessions/{sid}/board", headers=APP).json()["rev"] == 3
    ok = client.post(f"/v1/code/sessions/{sid}/board/ops", headers=APP, json={"rev": 3, "ops": [{"op": "run"}]})
    assert ok.status_code == 200 and ok.json()["state"] == "running"
    stale = client.post(f"/v1/code/sessions/{sid}/board/ops", headers=APP, json={"rev": 1, "ops": [{"op": "run"}]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "board.stale"
    assert stale.json()["error"]["board"]["rev"] == 3                         # the fresh board comes with it
    assert client.post(f"/v1/code/sessions/{sid}/board/ops", headers=APP, json={"rev": 3, "ops": []}).status_code == 422
    from conftest import bearer
    assert client.get(f"/v1/code/sessions/{sid}/board", headers=bearer("sbmcp_cleo")).status_code == 403


def test_export_preview_and_rules(client, code_env, fake):  # noqa: F811
    sid = _create(client).json()["id"]
    fake.routes[f"GET runner/sessions/{sid}/board"] = lambda req: httpx.Response(200, json=BOARD)
    r = client.post(f"/v1/code/sessions/{sid}/board/export", headers=APP, json={"target": "task", "preview": True})
    assert r.status_code == 200
    pv = r.json()["preview"]
    assert pv["count"] == 3 and pv["where"].startswith("Bacheca") and pv["cross_space"] is False
    r = client.post(f"/v1/code/sessions/{sid}/board/export", headers=APP, json={"target": "project", "preview": True,
                                                                              "project_id": "p1", "space_id": "sp"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "code.export_cross_space"
    fake.routes[f"GET runner/sessions/{sid}/board"] = lambda req: httpx.Response(200, json={**BOARD, "cards": []})
    r = client.post(f"/v1/code/sessions/{sid}/board/export", headers=APP, json={"target": "task"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "board.empty"


def test_export_writes_tasks_once(client, code_env, fake, monkeypatch):  # noqa: F811
    """«Salva come… ERI Task»: one list «Bacheca – …», one task per card, a stable uid: pressing twice adds nothing."""
    from assist.tasks import service as ts
    store = {"lists": {}, "tasks": {}}

    class Backend:
        async def lists(self):
            return [type("L", (), {"id": k, "name": v})() for k, v in store["lists"].items()]

        async def create_list(self, name, color=None):
            store["lists"]["l1"] = name
            return type("L", (), {"id": "l1", "name": name})()

    async def for_principal(p):
        return type("C", (), {"backend": Backend()})()

    async def create(ctx, list_id, raw):
        store["tasks"].setdefault(raw["uid"], raw)            # the same uid is the same task (CalDAV If-None-Match)

    monkeypatch.setattr(ts, "for_principal", for_principal)
    monkeypatch.setattr(ts, "create", create)
    monkeypatch.setattr(ts, "match_list", lambda lists, name: next((x for x in lists if x.name == name), None))
    sid = _create(client).json()["id"]
    fake.routes[f"GET runner/sessions/{sid}/board"] = lambda req: httpx.Response(200, json=BOARD)
    for _ in range(2):
        r = client.post(f"/v1/code/sessions/{sid}/board/export", headers=APP, json={"target": "task"})
        assert r.status_code == 200 and r.json()["written"] == 3, r.text
    assert len(store["tasks"]) == 3 and list(store["lists"].values()) == [r.json()["list"]]
    assert all(u.startswith(f"board.{sid}.") for u in store["tasks"])


def test_export_writes_tickets_with_idempotency_keys(client, code_env, fake, monkeypatch):  # noqa: F811
    from assist.tickets import client as tc
    calls = []

    async def call(method, path, *, as_user, via="eri", params=None, json=None, headers=None, timeout=15.0):
        calls.append((method, path, json, headers))
        return {"id": "t1"}

    monkeypatch.setattr(tc, "call", call)
    sid = _create(client).json()["id"]
    fake.routes[f"GET runner/sessions/{sid}/board"] = lambda req: httpx.Response(200, json=BOARD)
    r = client.post(f"/v1/code/sessions/{sid}/board/export", headers=APP,
                    json={"target": "project", "confirmed": True, "project_id": "p1", "space_id": "sp1"})
    assert r.status_code == 200, r.text
    assert r.json()["written"] == 3
    creates = [c for c in calls if c[1].endswith("/projects/p1/tickets")]
    assert [c[3]["Idempotency-Key"] for c in creates] == [f"{sid}/c_1", f"{sid}/c_2", f"{sid}/c_3"]
    assert any(c[1].endswith("/transition") and c[2] == {"status": "done"} for c in calls)     # the done card
    assert sum(1 for c in calls if c[1].endswith("/links") and c[2]["kind"] == "code_session") == 3


def test_preview_carries_the_price_of_a_paid_model(client, code_env, fake, monkeypatch):  # noqa: F811
    from assist import model_registry
    paid = type("M", (), {"paid": True, "cost": {"input_per_mtok": 3.0, "output_per_mtok": 15.0, "currency": "EUR"}})()
    free = type("M", (), {"paid": False, "cost": {}})()
    sid = _create(client).json()["id"]
    monkeypatch.setattr(model_registry, "load", lambda: type("R", (), {"models": {"cloud-m": paid, "local-m": free}})())

    def runner(req):
        to = req.url.params["to"]
        return httpx.Response(200, json={"card": "c_1", "to": to, "where": "api" if to == "cloud-m" else "server",
                                         "tokens_estimate": 1000, "prompt": "p", "deps": []})

    fake.routes[f"GET runner/sessions/{sid}/board/preview"] = runner
    r = client.get(f"/v1/code/sessions/{sid}/board/preview?card=c_1&to=cloud-m", headers=APP).json()
    assert r["price"] == {"amount": round((1000 * 3.0 + 4000 * 15.0) / 1e6, 6), "currency": "EUR", "assumed_output_tokens": 4000}
    assert client.get(f"/v1/code/sessions/{sid}/board/preview?card=c_1&to=local-m", headers=APP).json()["price"] is None
