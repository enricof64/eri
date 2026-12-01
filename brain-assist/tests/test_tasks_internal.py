# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/internal/tasks/*` (SPEC §36.11): a person's OWN tasks for mem0-api,
behind the internal service token. Fictional data."""
import pytest

H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")


@pytest.fixture
def stores(monkeypatch):
    """erin and finn each have their own store; gus has none."""
    from assist.tasks import resolve
    from conftest import MemTasks
    s = {"erin": MemTasks([{"id": 1, "title": "Pagare il bollo", "due": "2026-11-02", "priority": 2},
                           {"id": 2, "title": "Fatto", "done": True}]),
         "finn": MemTasks([{"id": 3, "title": "Task di Finn"}])}

    async def _resolve(user_id):
        st = s.get(user_id)
        return resolve.Resolved(st, "memory") if st else resolve.Resolved(None, "", "not_linked")
    monkeypatch.setattr(resolve, "resolve", _resolve)
    return s


def test_needs_the_internal_token(client, stores):
    assert client.get("/v1/internal/tasks?user_id=erin").status_code == 401
    assert client.get("/v1/internal/tasks?user_id=erin",
                      headers={"Authorization": "Bearer nope"}).status_code == 401


def test_not_configured_without_internal_token(client, stores, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "")
    assert client.get("/v1/internal/tasks?user_id=erin", headers=H).status_code == 503


def test_each_person_reads_their_own_store(client, stores):
    d = client.get("/v1/internal/tasks?user_id=erin", headers=H).json()
    assert d["configured"] and [t["title"] for t in d["tasks"]] == ["Pagare il bollo"]
    t = d["tasks"][0]
    assert t["id"] == stores["erin"].task("Pagare il bollo").ref
    assert t["due"] == "2026-11-02" and t["priority"] == 2 and t["list"] == "Inbox" and t["mine"]
    assert [x["title"] for x in client.get("/v1/internal/tasks?user_id=finn", headers=H).json()["tasks"]] \
        == ["Task di Finn"]
    done = client.get("/v1/internal/tasks?user_id=erin&done=true", headers=H).json()["tasks"]
    assert [x["title"] for x in done] == ["Fatto"]
    assert len(client.get("/v1/internal/tasks?user_id=erin&done=all", headers=H).json()["tasks"]) == 2


def test_not_linked_is_an_answer_on_reads_and_503_on_writes(client, stores):
    d = client.get("/v1/internal/tasks?user_id=gus", headers=H).json()
    assert d == {**d, "configured": False, "tasks": [], "reason": "not_linked"}
    assert client.get("/v1/internal/tasks/lists?user_id=gus", headers=H).json()["configured"] is False
    r = client.post("/v1/internal/tasks?user_id=gus", headers=H, json={"title": "x"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.not_configured"


def test_lists(client, stores):
    d = client.get("/v1/internal/tasks/lists?user_id=erin", headers=H).json()
    assert d["lists"] == [{"id": "inbox", "name": "Inbox", "readonly": False, "shared": False}]
    assert d["default_list_id"] == "inbox" and d["backend"] == "memory"


def test_create_update_delete_by_ref(client, stores):
    made = client.post("/v1/internal/tasks?user_id=erin", headers=H,
                       json={"title": "Chiamare l'idraulico", "due": "2026-11-05", "priority": 3,
                             "notes": "caldaia"})
    assert made.status_code == 201
    ref = made.json()["id"]
    t = stores["erin"].task("Chiamare l'idraulico")
    assert ref == t.ref and t.notes == "caldaia" and t.due == "2026-11-05" and t.priority == 3
    assert "Chiamare l'idraulico" not in [x.title for x in stores["finn"].rows.values()]
    up = client.patch(f"/v1/internal/tasks/{ref}?user_id=erin", headers=H,
                      json={"done": True, "due": None})
    t = stores["erin"].task("Chiamare l'idraulico")
    assert up.status_code == 200 and up.json()["done"] and t.done and not t.due
    # finn cannot reach erin's task by its ref: it is not in his store
    assert client.patch(f"/v1/internal/tasks/{ref}?user_id=finn", headers=H,
                        json={"done": True}).status_code == 404
    assert client.delete(f"/v1/internal/tasks/{ref}?user_id=erin", headers=H).status_code == 204
    assert "Chiamare l'idraulico" not in [x.title for x in stores["erin"].rows.values()]


def test_invalid_input(client, stores):
    assert client.get("/v1/internal/tasks?user_id=", headers=H).status_code == 422
    assert client.get("/v1/internal/tasks?user_id=../x", headers=H).status_code == 422
    assert client.get("/v1/internal/tasks?user_id=erin&done=maybe", headers=H).status_code == 422
    r = client.post("/v1/internal/tasks?user_id=erin", headers=H, json={"title": "x", "priority": 9})
    assert r.status_code == 422
