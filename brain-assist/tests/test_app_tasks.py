# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/app/*` tasks of the old app and the share sheet: served from the
caller's own task store (SPEC §36) in the pre-§36 shape. Fictional data."""
from conftest import bearer


def _tok(fake):
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    return bearer("sbmcp_e")


def test_list_create_update_on_the_own_store(client, fake, mem_tasks):
    h = _tok(fake)
    store = mem_tasks([{"id": 7, "title": "Pagare il bollo", "priority": 2, "due": "2026-11-02"},
                       {"id": 8, "title": "Fatto ieri", "done": True}])
    d = client.get("/v1/app/tasks", headers=h).json()
    ref = store.task("Pagare il bollo").ref
    assert d["tasks"] == [{"id": ref, "title": "Pagare il bollo", "done": False,
                           "due_date": store.task("Pagare il bollo").due, "priority": 2,
                           "project_id": "inbox", "description": ""}]
    assert [t["title"] for t in client.get("/v1/app/tasks?done=true", headers=h).json()["tasks"]] == ["Fatto ieri"]
    # the share sheet / Tasks screen: title, description, a due like the app sends it
    made = client.post("/v1/app/tasks", headers=h, json={
        "title": "Chiamare l'idraulico", "description": "caldaia", "due_date": "2026-11-05T09:00:00Z",
        "priority": 5}).json()
    t = store.task("Chiamare l'idraulico")
    assert made["id"] == t.ref and t.notes == "caldaia" and t.priority == 3 and t.due
    done = client.post(f"/v1/app/tasks/{ref}", headers=h, json={"done": True})
    assert done.status_code == 200 and done.json()["done"] and store.task("Pagare il bollo").done
    assert client.post("/v1/app/tasks/zzzzzz", headers=h, json={"done": True}).status_code == 404
    assert client.post(f"/v1/app/tasks/{ref}", headers=h, json={}).status_code == 422
    projs = client.get("/v1/app/tasks/projects", headers=h).json()["projects"]
    assert projs == [{"id": "inbox", "title": "Inbox", "hex_color": None}]
